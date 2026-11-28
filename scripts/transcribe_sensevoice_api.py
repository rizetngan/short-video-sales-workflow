#!/usr/bin/env python3
"""Generate paired TXT/SRT files from videos through the SenseVoice Gradio API."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from sensevoice_url import normalize_url


VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".flv"}
TIME_RE = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*"
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})(?:\s+.*)?$"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_api_url(value: str) -> str:
    return normalize_url(value)


def timestamp_ms(groups: tuple[str, ...]) -> int:
    hours, minutes, seconds, millis = map(int, groups)
    return (((hours * 60) + minutes) * 60 + seconds) * 1000 + millis


def validate_text(path: Path) -> dict[str, int | str]:
    content = path.read_text(encoding="utf-8-sig").strip()
    if not content:
        raise ValueError(f"Empty transcript: {path.name}")
    return {"characters": len(content), "bytes": path.stat().st_size}


def validate_srt(path: Path) -> dict[str, int | str]:
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    if not raw:
        raise ValueError(f"Empty SRT: {path.name}")
    blocks = re.split(r"\n\s*\n", raw)
    previous_start = -1
    subtitle_count = 0
    last_end = 0
    for block_number, block in enumerate(blocks, 1):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), -1)
        if timing_index < 0 or timing_index + 1 >= len(lines):
            raise ValueError(f"Invalid SRT block {block_number}: {path.name}")
        match = TIME_RE.match(lines[timing_index])
        if not match:
            raise ValueError(f"Invalid SRT timing in block {block_number}: {path.name}")
        values = match.groups()
        start = timestamp_ms(values[:4])
        end = timestamp_ms(values[4:])
        if start < previous_start or end <= start:
            raise ValueError(f"Non-monotonic SRT block {block_number}: {path.name}")
        previous_start = start
        last_end = end
        subtitle_count += 1
    return {"blocks": subtitle_count, "duration_ms": last_end, "bytes": path.stat().st_size}


def normalize_file_result(value: object) -> list[Path]:
    if value is None:
        return []
    if isinstance(value, (str, Path)):
        return [Path(value)]
    if isinstance(value, dict):
        candidate = value.get("path") or value.get("name")
        return [Path(candidate)] if candidate else []
    if isinstance(value, (list, tuple)):
        files: list[Path] = []
        for item in value:
            files.extend(normalize_file_result(item))
        return files
    return []


def choose_export(result: object, index: int, suffix: str) -> Path:
    if not isinstance(result, (list, tuple)) or len(result) <= index:
        raise ValueError("SenseVoice returned an unexpected response shape.")
    candidates = [path for path in normalize_file_result(result[index]) if path.suffix.lower() == suffix]
    candidates = [path for path in candidates if path.is_file()]
    if len(candidates) != 1:
        raise ValueError(f"SenseVoice returned {len(candidates)} usable {suffix} files; expected 1.")
    return candidates[0]


def call_api(video: Path, api_url: str, language: str, retries: int) -> tuple[Path, Path]:
    try:
        from gradio_client import Client, handle_file
    except ImportError as exc:
        raise RuntimeError(
            "Missing gradio_client. Run scripts/bootstrap_env.ps1 -Controller or install requirements-core.txt."
        ) from exc

    with tempfile.TemporaryDirectory(prefix="sensevoice-upload-") as directory:
        upload = Path(directory) / f"input{video.suffix.lower()}"
        try:
            os.link(video, upload)
        except OSError:
            shutil.copy2(video, upload)

        last_error: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                client = Client(api_url, verbose=False)
                result = client.predict(
                    files=[handle_file(str(upload))],
                    language=language,
                    keep_tags=False,
                    enable_diarization=False,
                    include_speaker=False,
                    custom_dir="",
                    export_formats=["txt", "srt"],
                    api_name="/transcribe",
                )
                return choose_export(result, 3, ".txt"), choose_export(result, 5, ".srt")
            except Exception as exc:  # Gradio wraps transport errors in several exception classes.
                last_error = exc
                if attempt < retries:
                    time.sleep(min(2 ** (attempt - 1), 4))
        raise RuntimeError(f"SenseVoice transcription failed after {retries} attempts: {last_error}")


def stage_pair(source_text: Path, source_srt: Path, target_text: Path, target_srt: Path, staging: Path) -> None:
    staging.mkdir(parents=True, exist_ok=True)
    staged_text = staging / target_text.name
    staged_srt = staging / target_srt.name
    shutil.copy2(source_text, staged_text)
    shutil.copy2(source_srt, staged_srt)
    validate_text(staged_text)
    validate_srt(staged_srt)
    target_text.parent.mkdir(parents=True, exist_ok=True)
    target_srt.parent.mkdir(parents=True, exist_ok=True)
    staged_text.replace(target_text)
    staged_srt.replace(target_srt)


def exact_stem_set(directory: Path, suffix: str) -> set[str]:
    return {path.stem for path in directory.glob(f"*{suffix}") if path.is_file()}


def run(args: argparse.Namespace) -> dict[str, object]:
    video_dir = args.video_dir.resolve()
    text_dir = args.text_dir.resolve()
    srt_dir = args.srt_dir.resolve()
    report_path = args.report.resolve()
    staging = args.staging_dir.resolve()
    api_url = safe_api_url(args.api_url)
    videos = sorted(
        path for path in video_dir.iterdir() if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES
    )
    if not videos:
        raise ValueError(f"No supported videos found in {video_dir}")
    duplicate_stems = {path.stem for path in videos if sum(v.stem == path.stem for v in videos) > 1}
    if duplicate_stems:
        raise ValueError(f"Video basenames are not unique: {sorted(duplicate_stems)}")

    text_dir.mkdir(parents=True, exist_ok=True)
    srt_dir.mkdir(parents=True, exist_ok=True)
    expected = {path.stem for path in videos}
    extras = sorted((exact_stem_set(text_dir, ".txt") | exact_stem_set(srt_dir, ".srt")) - expected)

    records: list[dict[str, object]] = []
    for video in videos:
        target_text = text_dir / f"{video.stem}.txt"
        target_srt = srt_dir / f"{video.stem}.srt"
        if target_text.exists() != target_srt.exists():
            raise ValueError(f"Incomplete transcript pair for {video.name}; TXT and SRT must both exist or both be absent.")
        status = "reused"
        if not target_text.exists():
            source_text, source_srt = call_api(video, api_url, args.language, args.retries)
            stage_pair(source_text, source_srt, target_text, target_srt, staging / video.stem)
            status = "generated"
        records.append(
            {
                "status": status,
                "video": {
                    "name": video.name,
                    "bytes": video.stat().st_size,
                    "modified_at_ns": video.stat().st_mtime_ns,
                },
                "text": {"name": target_text.name, **validate_text(target_text)},
                "srt": {"name": target_srt.name, **validate_srt(target_srt)},
            }
        )

    return {
        "schema_version": "1.0",
        "completed_at": utc_now(),
        "api": {"url": api_url, "api_name": "/transcribe", "language": args.language},
        "video_count": len(videos),
        "generated_count": sum(item["status"] == "generated" for item in records),
        "reused_count": sum(item["status"] == "reused" for item in records),
        "files": records,
        "errors": [],
        "warnings": (["ignored_orphan_transcripts:" + ",".join(extras)] if extras else []),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video-dir", type=Path, required=True)
    parser.add_argument("--text-dir", type=Path, required=True)
    parser.add_argument("--srt-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--staging-dir", type=Path, required=True)
    parser.add_argument("--api-url", default="http://127.0.0.1:7860")
    parser.add_argument("--language", default="auto", choices=["auto", "zh", "en", "yue", "ja", "ko"])
    parser.add_argument("--retries", type=int, default=3)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report_path = args.report.resolve()
    try:
        report = run(args)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": True, "report": str(report_path), "video_count": report["video_count"]}, ensure_ascii=False))
        return 0
    except Exception as exc:
        failure = {"schema_version": "1.0", "completed_at": utc_now(), "errors": [str(exc)]}
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
