#!/usr/bin/env python
"""Mix final videos from an exact, validated manifest instead of fuzzy text matches."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mix_video import (
    concat_videos_ffmpeg,
    get_video_duration,
    mix_bgm_after_preroll,
    parse_srt,
    shift_timestamp,
)

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
from portfolio_rules import assert_core_overlap_allowed, core_durations


def load_manifest(path: Path) -> dict[str, Any]:
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if manifest.get("schema_version") != "2.0":
        raise ValueError("Final manifest schema_version must be '2.0'.")
    if manifest.get("errors"):
        raise ValueError("Final manifest contains validation errors; mixing is blocked.")
    copies = manifest.get("copies")
    if not isinstance(copies, list) or not copies:
        raise ValueError("Final manifest has no executable copies.")
    return manifest


def manifest_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def progress_path_for(manifest_path: Path, log_path: Path, manifest_hash: str) -> Path:
    return log_path.with_name(f"mix_progress.{manifest_hash[:16]}.json")


def load_progress(path: Path, manifest_hash: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        progress = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"混剪进度文件无法解析，已安全阻断：{path}") from error
    if progress.get("schema_version") != "1.0" or progress.get("manifest_sha256") != manifest_hash:
        raise RuntimeError(f"混剪进度与当前 manifest 不一致，已安全阻断：{path}")
    if not isinstance(progress.get("completed_copy_ids"), list):
        raise RuntimeError(f"混剪进度缺少 completed_copy_ids，已安全阻断：{path}")
    return progress


def write_progress(path: Path, progress: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(progress, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def copy_output_path(copy_id: str, output_dir: Path) -> Path:
    return output_dir / f"{copy_id.replace(' ', '_')}.mp4"


def load_existing_combos(log_path: Path) -> list[tuple[str, list[str]]]:
    if not log_path.exists():
        return []
    combos: list[tuple[str, list[str]]] = []
    for index, line in enumerate(log_path.read_text(encoding="utf-8-sig").splitlines(), 1):
        parts = [part.strip() for part in line.split(" + ") if part.strip()]
        if parts:
            combos.append((f"历史成片_{index}", parts))
    return combos


def core_duration_map(copy: dict[str, Any]) -> dict[str, int]:
    return core_durations(list(copy.get("segments", [])))


def new_bridge_subtitle_blocks(copy: dict[str, Any], pre_roll_duration: float) -> list[dict[str, str]]:
    """Return only generated-bridge cues, shifted onto the final timeline."""
    blocks: list[dict[str, str]] = []
    offset = float(pre_roll_duration)
    for segment in copy.get("segments", []):
        video = Path(str(segment.get("video", "")))
        if str(segment.get("role", "")) == "bridge" and str(segment.get("asset_class", "")) == "new_generated":
            srt = Path(str(segment.get("srt", "")))
            if not srt.is_file():
                raise FileNotFoundError(f"{copy['copy_id']}: missing generated bridge SRT {srt}")
            for block in parse_srt(str(srt)):
                blocks.append({
                    "start": shift_timestamp(block["start"], offset),
                    "end": shift_timestamp(block["end"], offset),
                    "text": block["text"],
                })
        offset += get_video_duration(str(video))
    return blocks


def write_srt(blocks: list[dict[str, str]], path: Path) -> None:
    path.write_text(
        "".join(f"{index}\n{block['start']} --> {block['end']}\n{block['text']}\n\n" for index, block in enumerate(blocks, 1)),
        encoding="utf-8",
    )


def mux_subtitle_track(video_path: Path, subtitle_path: Path) -> None:
    """Mux a selectable MP4 subtitle stream without re-encoding video/audio."""
    temporary = video_path.with_name(f".{video_path.stem}.subtitles.mp4")
    import subprocess

    result = subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(video_path), "-i", str(subtitle_path),
            "-map", "0:v:0", "-map", "0:a?", "-map", "1:0",
            "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
            "-metadata:s:s:0", "language=chi", str(temporary),
        ],
        capture_output=True,
    )
    if result.returncode != 0:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
        raise RuntimeError(result.stderr.decode("utf-8", errors="ignore")[-500:])
    os.replace(temporary, video_path)


def validate_batch_repetition(copies: list[dict[str, Any]]) -> None:
    seen: list[tuple[str, dict[str, int]]] = []
    for copy in copies:
        core = core_duration_map(copy)
        for previous_id, previous_core in seen:
            assert_core_overlap_allowed(core, previous_core, label=f"{copy['copy_id']} 与 {previous_id}")
        seen.append((str(copy["copy_id"]), core))


def mix_copy(copy: dict[str, Any], bgm_dir: Path, output_dir: Path, existing: list[tuple[str, list[str]]], log_path: Path) -> str:
    copy_id = str(copy["copy_id"])
    safe_id = copy_id.replace(" ", "_")
    segments = list(copy.get("segments", []))
    if not segments:
        raise ValueError(f"{copy_id}: no segments")

    video_paths = [str(segment["video"]) for segment in segments]
    missing = [path for path in video_paths if not Path(path).exists()]
    if missing:
        raise FileNotFoundError(f"{copy_id}: missing segment video {missing[0]}")

    pre_roll = str(copy.get("pre_roll_video", ""))
    if pre_roll:
        if not Path(pre_roll).exists():
            raise FileNotFoundError(f"{copy_id}: missing pre-roll video {pre_roll}")
        video_paths.insert(0, pre_roll)
    pre_roll_duration = get_video_duration(pre_roll) if pre_roll else 0.0

    # Repetition is decided once by the portfolio optimizer from core K/P/CTA
    # durations. Pre-roll, bridge and BGM must never alter that decision here.
    signature = [Path(pre_roll).stem] if pre_roll else []
    signature.extend(str(segment["asset_base"]) for segment in segments)

    output_dir.mkdir(parents=True, exist_ok=True)
    temp_video = output_dir / f"{safe_id}__no_bgm_tmp.mp4"
    final_video = output_dir / f"{safe_id}.mp4"
    success, error = concat_videos_ffmpeg(video_paths, str(temp_video))
    if not success:
        raise RuntimeError(f"{copy_id}: FFmpeg concat failed: {error[-500:]}")
    try:
        bgm_ok, bgm_error, bgm_file = mix_bgm_after_preroll(str(temp_video), str(bgm_dir), str(final_video), pre_roll_duration)
        if not bgm_ok:
            raise RuntimeError(f"{copy_id}: BGM mix failed: {bgm_error[-500:]}")
        subtitle_blocks = new_bridge_subtitle_blocks(copy, pre_roll_duration)
        if subtitle_blocks:
            subtitle_path = output_dir / f"{safe_id}__new_bridge.srt"
            write_srt(subtitle_blocks, subtitle_path)
            try:
                mux_subtitle_track(final_video, subtitle_path)
            finally:
                if subtitle_path.exists():
                    try:
                        subtitle_path.unlink()
                    except OSError:
                        pass
    finally:
        if temp_video.exists():
            try:
                temp_video.unlink()
            except OSError:
                pass

    existing.append((copy_id, signature))
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(" + ".join(signature) + f" + BGM:{Path(bgm_file).stem}\n")
    print(f"mixed={copy_id}")
    print(f"bgm={Path(bgm_file).name}")
    return str(final_video)


def main() -> None:
    parser = argparse.ArgumentParser(description="Mix videos from a validated exact manifest.")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--bgm-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--log-file", type=Path, required=True)
    args = parser.parse_args()

    if not args.bgm_dir.exists() or not any(args.bgm_dir.iterdir()):
        raise ValueError(f"BGM folder is missing or empty: {args.bgm_dir}")
    manifest = load_manifest(args.manifest)
    manifest_hash = manifest_sha256(args.manifest)
    progress_path = progress_path_for(args.manifest, args.log_file, manifest_hash)
    progress = load_progress(progress_path, manifest_hash)
    if progress is None:
        progress = {
            "schema_version": "1.0",
            "manifest_sha256": manifest_hash,
            "status": "running",
            "completed_copy_ids": [],
            "outputs": {},
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        write_progress(progress_path, progress)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    existing = load_existing_combos(args.log_file)
    validate_batch_repetition(manifest["copies"])
    outputs = []
    completed = set(str(item) for item in progress["completed_copy_ids"])
    for copy in manifest["copies"]:
        copy_id = str(copy["copy_id"])
        final_path = copy_output_path(copy_id, args.output)
        if copy_id in completed and final_path.exists() and final_path.stat().st_size > 0:
            outputs.append(str(final_path))
            print(f"resumed={copy_id}")
            continue
        completed.discard(copy_id)
        output = mix_copy(copy, args.bgm_dir, args.output, existing, args.log_file)
        outputs.append(output)
        completed.add(copy_id)
        progress["completed_copy_ids"] = [str(item["copy_id"]) for item in manifest["copies"] if str(item["copy_id"]) in completed]
        progress["outputs"] = {str(item["copy_id"]): str(copy_output_path(str(item["copy_id"]), args.output)) for item in manifest["copies"] if str(item["copy_id"]) in completed}
        progress["updated_at"] = datetime.now(timezone.utc).isoformat()
        write_progress(progress_path, progress)
    progress["status"] = "passed"
    progress["completed_at"] = datetime.now(timezone.utc).isoformat()
    progress["updated_at"] = progress["completed_at"]
    write_progress(progress_path, progress)
    print(f"generated={len(outputs)}")
    print(f"output={args.output}")


if __name__ == "__main__":
    main()
