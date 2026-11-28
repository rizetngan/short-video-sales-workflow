#!/usr/bin/env python
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".wmv"}
ROOT = Path(__file__).resolve().parents[1]
WINDOWS_SAFE_PATH_LIMIT = 240


def command_environment():
    env = os.environ.copy()
    configured = env.get("AUDIO_SEPARATOR_MODEL_DIR")
    if configured:
        model_dir = Path(configured).expanduser()
        if not model_dir.is_absolute():
            raise RuntimeError("AUDIO_SEPARATOR_MODEL_DIR 必须是绝对路径。")
    else:
        model_dir = ROOT / ".cache" / "audio-separator-models"
    env["AUDIO_SEPARATOR_MODEL_DIR"] = str(model_dir.resolve())
    return env


def run(cmd, cwd=None):
    result = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, env=command_environment())
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        if not detail:
            # 子进程无输出即失败（例如损坏的 audio-separator.exe 静默退出），
            # 给出可读线索，避免 error 字段为空导致问题被掩盖。
            detail = f"子进程无输出即失败 (exit={result.returncode})，命令：{' '.join(str(c) for c in cmd)}"
        raise RuntimeError(detail)
    return result


def safe_name(name):
    return re.sub(r'[<>:"/\\|?*]+', "_", name)


def choose_work_stem(video_path, work_dir, model_name):
    """Choose a deterministic short basename when separator output may exceed MAX_PATH.

    User-facing video/SRT names stay unchanged. Only temporary BGM work files are
    shortened, and the hash prevents collisions between long source names.
    """
    original_stem = safe_name(video_path.stem)
    item_work = work_dir / original_stem
    model_stem = safe_name(Path(model_name).stem) if model_name else "model"
    expected_stem_output = item_work / "stems" / f"{original_stem}_(Vocals)_{model_stem}.wav"
    if len(str(expected_stem_output)) <= WINDOWS_SAFE_PATH_LIMIT:
        return original_stem, False
    digest = hashlib.sha256(video_path.name.encode("utf-8")).hexdigest()[:16]
    return f"clip-{digest}", True


def find_audio_separator():
    # 本项目 venv 内置的 audio-separator.exe 控制台包装在本机已损坏
    # （连 --help 都退出码 1 且无任何输出），旧的 `python -m audio_separator`
    # 回退方式也因该包没有 __main__ 守卫而无法启动。因此直接以模块入口
    # audio_separator.utils.cli:main 调用，稳定可用。
    return [sys.executable, "-c", "from audio_separator.utils.cli import main; main()"]


def extract_audio(video_path, audio_path):
    run([
        "ffmpeg", "-y",
        "-i", str(video_path),
        "-vn",
        "-ac", "2",
        "-ar", "44100",
        str(audio_path),
    ])


def separate_vocals(audio_path, stems_dir, model_name):
    stems_dir.mkdir(parents=True, exist_ok=True)
    cmd = find_audio_separator() + [str(audio_path)]
    if model_name:
        cmd += ["--model_filename", model_name]
    cmd += ["--output_dir", str(stems_dir), "--output_format", "WAV", "--single_stem", "Vocals"]
    run(cmd)

    candidates = sorted(stems_dir.glob("*Vocals*.wav")) + sorted(stems_dir.glob("*vocals*.wav"))
    if not candidates:
        candidates = sorted(stems_dir.glob("*_(Vocals)_*.wav")) + sorted(stems_dir.glob("*Vocals*.WAV"))
    if not candidates:
        wavs = sorted(stems_dir.glob("*.wav")) + sorted(stems_dir.glob("*.WAV"))
        if len(wavs) == 1:
            candidates = wavs
    if not candidates:
        raise RuntimeError(f"未找到人声分离结果：{stems_dir}")
    return candidates[0]


def mux_video_with_audio(video_path, vocal_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    run([
        "ffmpeg", "-y",
        "-i", str(video_path),
        "-i", str(vocal_path),
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac",
        "-shortest",
        str(output_path),
    ])


def copy_matching_srt(input_video, output_video, input_dir, output_dir):
    src = input_dir / f"{input_video.stem}.srt"
    if not src.exists():
        return None
    dst = output_dir / f"{output_video.stem}.srt"
    shutil.copy2(src, dst)
    return dst


def process_video(video_path, input_dir, output_dir, work_dir, model_name):
    stem, shortened_for_path = choose_work_stem(video_path, work_dir, model_name)
    output_video = output_dir / f"{video_path.stem}_去BGM{video_path.suffix}"
    output_srt = output_dir / f"{video_path.stem}_去BGM.srt"
    source_srt = input_dir / f"{video_path.stem}.srt"
    if output_video.exists() and (not source_srt.exists() or output_srt.exists()):
        return {
            "source_video": str(video_path),
            "output_video": str(output_video),
            "output_srt": str(output_srt) if output_srt.exists() else "",
            "vocal_audio": "",
            "work_stem": stem,
            "work_stem_shortened": shortened_for_path,
            "status": "reused",
        }

    item_work = work_dir / stem
    item_work.mkdir(parents=True, exist_ok=True)

    audio_path = item_work / f"{stem}.wav"
    extract_audio(video_path, audio_path)
    vocal_path = separate_vocals(audio_path, item_work / "stems", model_name)

    mux_video_with_audio(video_path, vocal_path, output_video)
    output_srt = copy_matching_srt(video_path, output_video, input_dir, output_dir)

    return {
        "source_video": str(video_path),
        "output_video": str(output_video),
        "output_srt": str(output_srt) if output_srt else "",
        "vocal_audio": str(vocal_path),
        "work_stem": stem,
        "work_stem_shortened": shortened_for_path,
        "status": "success",
    }


def main():
    parser = argparse.ArgumentParser(description="Batch remove BGM from pure videos by keeping separated vocals.")
    parser.add_argument("--input", required=True, help="Folder containing pure videos and matching SRT files")
    parser.add_argument("--output", required=True, help="Folder for BGM-removed videos and copied SRT files")
    parser.add_argument("--work", help="Temporary work folder; defaults to output/.bgm-work")
    parser.add_argument("--model", default="", help="audio-separator model filename; omit to use audio-separator's default model")
    parser.add_argument("--report", help="JSON report path; defaults to output/remove_bgm_report.json")
    args = parser.parse_args()

    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work) if args.work else output_dir / ".bgm-work"
    report_path = Path(args.report) if args.report else output_dir / "remove_bgm_report.json"

    if not input_dir.exists():
        raise SystemExit(f"输入目录不存在：{input_dir}")

    output_dir.mkdir(parents=True, exist_ok=True)
    videos = [p for p in sorted(input_dir.iterdir()) if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
    if not videos:
        raise SystemExit(f"没有找到视频文件：{input_dir}")

    results = []
    for video_path in videos:
        try:
            results.append(process_video(video_path, input_dir, output_dir, work_dir, args.model))
        except Exception as exc:
            work_stem, shortened_for_path = choose_work_stem(video_path, work_dir, args.model)
            results.append({
                "source_video": str(video_path),
                "output_video": "",
                "output_srt": "",
                "vocal_audio": "",
                "work_stem": work_stem,
                "work_stem_shortened": shortened_for_path,
                "status": "failed",
                "error": str(exc),
            })

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    failures = [r for r in results if r["status"] not in {"success", "reused"}]
    print(f"Processed: {len(results)}, success: {len(results) - len(failures)}, failed: {len(failures)}")
    print(f"Report: {report_path}")
    if failures:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
