#!/usr/bin/env python
import argparse
import json
import random
import subprocess
from pathlib import Path


AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}


def run(cmd):
    result = subprocess.run(cmd, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result


def ffprobe_duration(path):
    result = run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ])
    return float(result.stdout.strip())


def choose_bgm(bgm_dir, seed=None):
    files = [p for p in sorted(Path(bgm_dir).iterdir()) if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    if not files:
        raise RuntimeError(f"BGM 文件夹没有可用音频：{bgm_dir}")
    rng = random.Random(seed)
    return rng.choice(files)


def build_filter(total_duration, preroll_duration, fade_in, fade_out):
    post_duration = max(0.1, total_duration - preroll_duration)
    fade_out = min(fade_out, max(0.05, post_duration / 2))
    fade_out_start = max(0.0, post_duration - fade_out)
    delay_ms = max(0, int(round(preroll_duration * 1000)))
    return (
        f"[1:a]atrim=0:{post_duration:.3f},asetpts=PTS-STARTPTS,"
        f"volume=-12dB,"
        f"afade=t=in:st=0:d={fade_in:.3f},"
        f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},"
        f"adelay={delay_ms}|{delay_ms}[bgm];"
        f"[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=0[a]"
    )


def mix_bgm(input_video, bgm_file, output_video, preroll_duration, fade_in, fade_out):
    total_duration = ffprobe_duration(input_video)
    if preroll_duration >= total_duration:
        raise RuntimeError("前贴时长大于或等于成片时长，无法在前贴后混入 BGM")
    filter_complex = build_filter(total_duration, preroll_duration, fade_in, fade_out)
    Path(output_video).parent.mkdir(parents=True, exist_ok=True)
    run([
        "ffmpeg", "-y",
        "-i", str(input_video),
        "-stream_loop", "-1",
        "-i", str(bgm_file),
        "-filter_complex", filter_complex,
        "-map", "0:v:0",
        "-map", "[a]",
        "-c:v", "copy",
        "-c:a", "aac",
        "-shortest",
        str(output_video),
    ])


def main():
    parser = argparse.ArgumentParser(description="Randomly mix BGM after the pre-roll timeline at -12dB with fades.")
    parser.add_argument("--input-video", required=True)
    parser.add_argument("--bgm-dir", required=True)
    parser.add_argument("--output-video", required=True)
    parser.add_argument("--preroll-duration", type=float, required=True, help="Pre-roll duration in seconds")
    parser.add_argument("--fade-in", type=float, default=1.0)
    parser.add_argument("--fade-out", type=float, default=1.5)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--report")
    args = parser.parse_args()

    bgm = choose_bgm(args.bgm_dir, args.seed)
    mix_bgm(args.input_video, bgm, args.output_video, args.preroll_duration, args.fade_in, args.fade_out)

    report = {
        "input_video": str(args.input_video),
        "output_video": str(args.output_video),
        "bgm_file": str(bgm),
        "preroll_duration": args.preroll_duration,
        "bgm_volume": "-12dB",
        "fade_in": args.fade_in,
        "fade_out": args.fade_out,
    }
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
