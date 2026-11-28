import argparse
import json
import os
import re
import shutil
import subprocess
import docx


VIDEO_EXTENSIONS = [".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv"]


def clean_text(text):
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", text)).lower()


def parse_srt(srt_path):
    content = ""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            with open(srt_path, "r", encoding=encoding) as f:
                content = f.read()
            if content.strip():
                break
        except UnicodeDecodeError:
            continue

    content = content.replace("\r\n", "\n").strip() + "\n"
    pattern = re.compile(
        r"(\d+)\n(\d{2}:\d{2}:\d{2},\d{3}) --> (\d{2}:\d{2}:\d{2},\d{3})\n((?:.|\n)*?)(?=\n\d+\n|\Z)"
    )
    blocks = []
    for seq, start, end, text in pattern.findall(content):
        blocks.append({"seq": seq, "start": start, "end": end, "text": text.strip()})
    return blocks


def seconds_to_srt_time(total):
    total = max(0.0, total)
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    seconds = int(total % 60)
    millis = int(round((total - int(total)) * 1000))
    if millis == 1000:
        millis = 0
        seconds += 1
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def time_str_to_seconds(t_str):
    h, m, s_ms = t_str.split(":")
    s, ms = s_ms.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def load_word_library(word_path):
    if not os.path.exists(word_path):
        raise FileNotFoundError(f"Word library path does not exist: {word_path}")

    doc = docx.Document(word_path)
    full_clean_text = ""
    for p in doc.paragraphs:
        txt = p.text.strip()
        if txt and not txt.startswith("一、") and not txt.startswith("（"):
            full_clean_text += clean_text(txt)
    return full_clean_text


def find_video_file(base_name, folder):
    candidate_names = {base_name + ext for ext in VIDEO_EXTENSIONS}
    candidate_names.update({base_name + ext.upper() for ext in VIDEO_EXTENSIONS})
    for filename in os.listdir(folder):
        if filename in candidate_names:
            path = os.path.join(folder, filename)
            if os.path.isfile(path):
                return path
    return None


def run_ffmpeg(cmd):
    result = subprocess.run(cmd, capture_output=True, text=True, errors="ignore")
    return result.returncode == 0, result.stderr


def cut_video_range(video_path, out_video, start_time=None, end_time=None):
    cmd = ["ffmpeg", "-y"]
    if start_time:
        cmd += ["-ss", start_time]
    if end_time:
        cmd += ["-to", end_time]
    cmd += ["-i", video_path, "-c", "copy", out_video]
    ok, err = run_ffmpeg(cmd)
    if ok:
        return True, "copy"

    cmd = ["ffmpeg", "-y"]
    if start_time:
        cmd += ["-ss", start_time]
    if end_time:
        cmd += ["-to", end_time]
    cmd += ["-i", video_path, "-c:v", "libx264", "-c:a", "aac", out_video]
    ok, err = run_ffmpeg(cmd)
    if ok:
        return True, "re-encode"
    return False, err


def write_shifted_srt(blocks, start_seconds, output_path):
    kept = []
    for block in blocks:
        if time_str_to_seconds(block["end"]) <= start_seconds:
            continue
        kept.append(block)

    with open(output_path, "w", encoding="utf-8") as f:
        for idx, block in enumerate(kept, 1):
            start = seconds_to_srt_time(time_str_to_seconds(block["start"]) - start_seconds)
            end = seconds_to_srt_time(time_str_to_seconds(block["end"]) - start_seconds)
            f.write(f"{idx}\n{start} --> {end}\n{block['text']}\n\n")
    return len(kept)


def copy_full_pure(video_path, srt_path, pure_dir, base_name):
    video_ext = os.path.splitext(video_path)[1]
    pure_video = os.path.join(pure_dir, f"{base_name}_纯视频{video_ext}")
    pure_srt = os.path.join(pure_dir, f"{base_name}_纯视频.srt")
    shutil.copy2(video_path, pure_video)
    shutil.copy2(srt_path, pure_srt)
    return pure_video, pure_srt


def process_pre_roll(srt_dir, video_dir, word_path, preroll_dir, pure_dir, report_path=None):
    os.makedirs(preroll_dir, exist_ok=True)
    os.makedirs(pure_dir, exist_ok=True)

    print(f"Loading Word clean library: {word_path}")
    word_library = load_word_library(word_path)
    if not word_library:
        raise RuntimeError("Clean Word library is empty or unreadable.")

    files = [
        f for f in os.listdir(srt_dir)
        if os.path.isfile(os.path.join(srt_dir, f)) and f.lower().endswith(".srt")
    ]
    results = []
    print(f"Found {len(files)} SRT files to process.")

    for filename in sorted(files):
        srt_path = os.path.join(srt_dir, filename)
        base_name = os.path.splitext(filename)[0]
        video_path = find_video_file(base_name, video_dir)
        item = {"base_name": base_name, "srt": srt_path, "video": video_path or "", "status": ""}

        if not video_path:
            item.update({"status": "missing_video", "error": "No matching video file"})
            results.append(item)
            print(f"[Warning] Missing video for {filename}")
            continue

        blocks = parse_srt(srt_path)
        if not blocks:
            item.update({"status": "invalid_srt", "error": "Empty or invalid SRT"})
            results.append(item)
            print(f"[Warning] Invalid SRT: {filename}")
            continue

        start_block = None
        for block in blocks:
            normalized = clean_text(block["text"])
            if len(normalized) >= 2 and normalized in word_library:
                start_block = block
                break

        video_ext = os.path.splitext(video_path)[1]
        if not start_block:
            preroll_video = os.path.join(preroll_dir, f"{base_name}_前贴{video_ext}")
            shutil.copy2(video_path, preroll_video)
            item.update({
                "status": "whole_video_preroll",
                "official_start": "",
                "preroll_video": preroll_video,
                "pure_video": "",
                "pure_srt": "",
            })
            results.append(item)
            print(f"[Warning] No official copy matched; copied whole video as pre-roll: {base_name}")
            continue

        start_seconds = time_str_to_seconds(start_block["start"])
        official_start_ffmpeg = start_block["start"].replace(",", ".")

        if start_seconds < 0.5:
            pure_video, pure_srt = copy_full_pure(video_path, srt_path, pure_dir, base_name)
            item.update({
                "status": "no_preroll",
                "official_start": start_block["start"],
                "preroll_video": "",
                "pure_video": pure_video,
                "pure_srt": pure_srt,
            })
            results.append(item)
            print(f"No pre-roll detected: {base_name}")
            continue

        preroll_video = os.path.join(preroll_dir, f"{base_name}_前贴{video_ext}")
        pure_video = os.path.join(pure_dir, f"{base_name}_纯视频{video_ext}")
        pure_srt = os.path.join(pure_dir, f"{base_name}_纯视频.srt")

        ok_pre, pre_mode = cut_video_range(video_path, preroll_video, end_time=official_start_ffmpeg)
        ok_pure, pure_mode = cut_video_range(video_path, pure_video, start_time=official_start_ffmpeg)
        srt_count = write_shifted_srt(blocks, start_seconds, pure_srt)

        if ok_pre and ok_pure:
            item.update({
                "status": "success",
                "official_start": start_block["start"],
                "matched_text": start_block["text"],
                "preroll_video": preroll_video,
                "pure_video": pure_video,
                "pure_srt": pure_srt,
                "pure_srt_blocks": srt_count,
                "preroll_cut_mode": pre_mode,
                "pure_cut_mode": pure_mode,
            })
            print(f"[Success] {base_name}: pre-roll + pure video saved")
        else:
            item.update({
                "status": "failed",
                "official_start": start_block["start"],
                "error": f"pre_roll={pre_mode}; pure={pure_mode}",
            })
            print(f"[Error] Failed cutting {base_name}")
        results.append(item)

    if report_path:
        os.makedirs(os.path.dirname(report_path), exist_ok=True)
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)

    failures = [r for r in results if r["status"] in {"missing_video", "invalid_srt", "failed"}]
    print(f"Done. total={len(results)}, failures={len(failures)}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extract pre-roll and pure videos with shifted SRT.")
    parser.add_argument("--srt-dir", help="Directory containing SRT files")
    parser.add_argument("--video-dir", help="Directory containing matching video files")
    parser.add_argument("--input", help="Legacy input directory containing SRT and video files")
    parser.add_argument("--word", required=True, help="Path to clean Word copywriting file (.docx)")
    parser.add_argument("--output", help="Legacy pre-roll output folder")
    parser.add_argument("--preroll-output", help="Output folder for pre-roll videos")
    parser.add_argument("--pure-output", help="Output folder for pure videos and shifted SRT files")
    parser.add_argument("--report", help="JSON report path")
    args = parser.parse_args()

    resolved_srt_dir = args.srt_dir if args.srt_dir else args.input
    resolved_video_dir = args.video_dir if args.video_dir else resolved_srt_dir
    if not resolved_srt_dir:
        raise SystemExit("Must specify --srt-dir or --input.")

    preroll_output = args.preroll_output or args.output
    if not preroll_output:
        preroll_output = os.path.join(resolved_video_dir, "前贴")
    pure_output = args.pure_output or os.path.join(os.path.dirname(preroll_output), "纯视频")
    report = args.report or os.path.join(os.path.dirname(preroll_output), "pre_roll_report.json")

    process_pre_roll(resolved_srt_dir, resolved_video_dir, args.word, preroll_output, pure_output, report)
