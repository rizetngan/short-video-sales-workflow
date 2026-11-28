#!/usr/bin/env python3
"""Create missing bridge SRT files without overwriting user-provided subtitles."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import transcribe_sensevoice_api as transcribe


VIDEO_SUFFIXES = transcribe.VIDEO_SUFFIXES


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def srt_text(path: Path) -> str:
    lines = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        value = line.strip()
        if not value or value.isdigit() or "-->" in value:
            continue
        lines.append(value)
    return "".join(lines)


def source_bridges(path: Path) -> dict[str, str]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    result: dict[str, str] = {}
    for recipe in payload:
        for segment in recipe.get("segments", []):
            if segment.get("role") != "bridge":
                continue
            bridge_id = str(segment.get("bridge_id", "")).strip()
            text = str(segment.get("text", "")).strip()
            if not bridge_id or not text:
                raise ValueError("桥接来源映射缺少 bridge_id 或文本")
            previous = result.setdefault(bridge_id, text)
            if previous != text:
                raise ValueError(f"桥接 ID 对应多个文本：{bridge_id}")
    return result


def copy_asr_text(source: Path, target: Path) -> dict[str, object]:
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_name(f".{target.name}.tmp")
    shutil.copy2(source, staged)
    detail = transcribe.validate_text(staged)
    os.replace(staged, target)
    return detail


def copy_asr_srt(source: Path, target: Path, staging_dir: Path) -> dict[str, object]:
    """Atomically install the SRT returned by SenseVoice without rewriting it."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged = staging_dir / target.name
    shutil.copy2(source, staged)
    detail = transcribe.validate_srt(staged)
    if target.exists():
        raise FileExistsError(f"桥接 SRT 已在生成期间出现，拒绝覆盖：{target.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staged, target)
    return detail


def ensure(
    bridge_dir: Path, source_map: Path, report: Path, staging_dir: Path, cache_text_dir: Path,
    api_url: str, language: str, retries: int, ffprobe: str,
    duration_reader: Callable[[Path, str], int] | None = None,
    asr_call: Callable[[Path, str, str, int], tuple[Path, Path]] = transcribe.call_api,
) -> dict[str, object]:
    bridge_dir = bridge_dir.resolve()
    bridges = source_bridges(source_map.resolve())
    videos = sorted(path for path in bridge_dir.iterdir() if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES)
    srts = {path.stem: path for path in bridge_dir.glob("*.srt") if path.is_file()}
    video_stems = {path.stem for path in videos}
    extras = sorted(set(srts) - video_stems)
    if extras:
        raise ValueError("桥接目录存在没有视频的 SRT：" + "；".join(extras[:10]))
    duplicate_stems = {path.stem for path in videos if sum(other.stem == path.stem for other in videos) > 1}
    if duplicate_stems:
        raise ValueError("桥接视频 basename 不唯一：" + "；".join(sorted(duplicate_stems)))

    records: list[dict[str, object]] = []
    for video in videos:
        target = bridge_dir / f"{video.stem}.srt"
        if target.exists():
            matched_ids = [bridge_id for bridge_id, text in bridges.items() if normalize_text(text) == normalize_text(srt_text(target))]
            records.append({
                "video": video.name, "srt": target.name, "status": "reused",
                "asset_class": "historical_reuse",
                **({"bridge_id": matched_ids[0]} if len(matched_ids) == 1 else {}),
                "srt_detail": transcribe.validate_srt(target),
            })
            continue

        method = "generated"
        match_detail: dict[str, object] = {}
        text_path, srt_path = asr_call(video, api_url, language, retries)
        asr_detail = copy_asr_text(text_path, cache_text_dir / f"{video.stem}.txt")
        srt_detail = copy_asr_srt(srt_path, target, staging_dir / video.stem)
        match_detail = {"asr_text": asr_detail}
        records.append({
            "video": video.name, "srt": target.name, "status": method,
            "asset_class": "new_generated",
            "srt_detail": srt_detail, **match_detail,
        })

    return {
        "schema_version": "1.0", "completed_at": utc_now(), "bridge_dir": str(bridge_dir),
        "source_map": str(source_map.resolve()), "video_count": len(videos),
        "generated_count": sum(item["status"] != "reused" for item in records),
        "reused_count": sum(item["status"] == "reused" for item in records), "files": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bridge-dir", type=Path, required=True)
    parser.add_argument("--source-map", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--staging-dir", type=Path, required=True)
    parser.add_argument("--cache-text-dir", type=Path, required=True)
    parser.add_argument("--api-url", default="http://127.0.0.1:7860")
    parser.add_argument("--language", default="auto", choices=["auto", "zh", "en", "yue", "ja", "ko"])
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--ffprobe", default="ffprobe")
    args = parser.parse_args()
    try:
        payload = ensure(**vars(args))
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "report": str(args.report), "generated_count": payload["generated_count"]}, ensure_ascii=False))
        return 0
    except Exception as error:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps({"schema_version": "1.0", "completed_at": utc_now(), "error": str(error)}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "blocked", "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
