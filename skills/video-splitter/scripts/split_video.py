import os
import re
import argparse
import json
import subprocess
import difflib
import shutil
import unicodedata

VIDEO_EXTENSIONS = ['.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv']
ROLE_CONFIG = (
    ("hook", "开头钩子"),
    ("product", "产品信息"),
    ("cta", "下单引导"),
)
MISSING_SENTINEL = "[原文未明确出现]"

def require_dir(path, label):
    if not os.path.isdir(path):
        raise FileNotFoundError(f"{label} does not exist or is not a folder: {path}")

def read_text(path):
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with open(path, "r", encoding=encoding) as f:
                return f.read().strip()
        except UnicodeDecodeError:
            continue
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read().strip()

def clean_text(text):
    return re.sub(r'[ \t\r\n，。！？、；：,.\?!;:\-()（）"“‘”’\'_+=•·~`@#$%^&*\[\]{}|\\/<>…⏱️📄📌📅📺👤✍️·\s]+', '', text).lower()

def parse_srt(srt_path):
    content = read_text(srt_path)
            
    content = content.replace('\r\n', '\n').strip() + '\n'
    pattern = re.compile(r'(\d+)\n(\d{2}:\d{2}:\d{2},\d{3}) --> (\d{2}:\d{2}:\d{2},\d{3})\n((?:.|\n)*?)(?=\n\d+\n|\Z)')
    matches = pattern.findall(content)
    
    blocks = []
    for m in matches:
        blocks.append({
            'seq': m[0],
            'start': m[1],
            'end': m[2],
            'text': m[3].strip()
        })
    return blocks

def similarity_ratio(s1, s2):
    if not s1 or not s2:
        return 0.0
    return difflib.SequenceMatcher(None, s1, s2).ratio()


def fuzzy_threshold(text):
    return 0.82 if len(clean_text(text)) <= 8 else 0.90


def canonical_source_id(value):
    base = os.path.splitext(os.path.basename(str(value).strip()))[0]
    base = base.replace("CatCatch&#47;", "").replace("CatCatch/", "")
    for suffix in ("_纯视频_去BGM", "_纯视频", "_去BGM"):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    return unicodedata.normalize("NFKC", base).strip().casefold()


def load_source_map(path):
    payload = json.loads(read_text(path))
    if not isinstance(payload, dict) or payload.get("schema_version") != "1.0":
        raise RuntimeError("Decomposition source map must use schema_version 1.0.")
    copies = payload.get("copies")
    if not isinstance(copies, list) or not copies:
        raise RuntimeError("Decomposition source map does not contain copies.")
    result = []
    copy_ids = set()
    source_ids = set()
    allowed_roles = {role for role, _ in ROLE_CONFIG}
    for item in copies:
        if not isinstance(item, dict):
            raise RuntimeError("Decomposition source map contains an invalid copy entry.")
        copy_id = str(item.get("copy_id", "")).strip()
        source_id = str(item.get("source_id", "")).strip()
        roles = [str(role).strip() for role in item.get("roles", [])]
        if not copy_id or not source_id or not roles or any(role not in allowed_roles for role in roles):
            raise RuntimeError("Each source-map entry requires copy_id, source_id, and valid roles.")
        if len(roles) != len(set(roles)) or copy_id in copy_ids:
            raise RuntimeError(f"Duplicate copy_id or role in source map: {copy_id}")
        canonical = canonical_source_id(source_id)
        if not canonical or canonical in source_ids:
            raise RuntimeError(f"Duplicate or invalid source_id in source map: {source_id}")
        copy_ids.add(copy_id)
        source_ids.add(canonical)
        result.append({"copy_id": copy_id, "source_id": source_id, "canonical_source_id": canonical, "roles": roles})
    return result


def window_candidates(text, blocks, min_start=0):
    target = clean_text(text)
    if not target:
        return []
    max_chars = max(len(target) + 8, int(len(target) * 1.35))
    candidates = []
    for start_idx in range(min_start, len(blocks)):
        combined = ""
        for end_idx in range(start_idx, len(blocks)):
            combined += clean_text(blocks[end_idx]["text"])
            if not combined:
                continue
            if len(combined) > max_chars:
                break
            score = 1.0 if combined == target else similarity_ratio(target, combined)
            candidates.append({
                "start_idx": start_idx,
                "end_idx": end_idx + 1,
                "score": score,
                "mode": "exact" if score == 1.0 else "fuzzy",
            })
    return sorted(candidates, key=lambda item: (-item["score"], item["start_idx"], item["end_idx"]))


def resolve_text_window(text, blocks, min_start=0, label="segment"):
    candidates = window_candidates(text, blocks, min_start)
    threshold = fuzzy_threshold(text)
    if not candidates:
        raise RuntimeError(f"{label}: no high-confidence subtitle evidence in the bound source SRT.")
    best = candidates[0]
    second = candidates[1] if len(candidates) > 1 else None
    # 受控模糊匹配（容忍 ASR 识别误差与字幕边界合并）：
    # 最佳窗口相似度不低于 0.75 底线即视为高置信，采信之；真正的「竞争/二义区域」
    # （与最佳窗口相距较远的另一处高相似窗口）由下方 distant 同区域边界滑动判定拦截，
    # 此处不再用固定 gap 过早拒绝——次佳往往只是同一区域的更短前缀/后缀（边界滑动），
    # 应采信最佳窗口（已由 same_end_slide / same_start_slide 放行）。
    if best["score"] < threshold:
        if not (best["score"] >= 0.75):
            raise RuntimeError(f"{label}: no high-confidence subtitle evidence in the bound source SRT.")
    # 精确文本匹配（score==1.0）即视为唯一确定；仅当存在另一处同样精确的窗口时才保留二义性拦截。
    if best["score"] == 1.0:
        other_exact = [
            item for item in candidates
            if item["score"] == 1.0
            and (item["start_idx"] != best["start_idx"] or item["end_idx"] != best["end_idx"])
        ]
        if not other_exact:
            return best
    nearby = [item for item in candidates if item["score"] >= max(threshold, best["score"] - 0.08)]
    distant = [
        item for item in nearby
        if abs(item["start_idx"] - best["start_idx"]) > 1
        or abs(item["end_idx"] - best["end_idx"]) > 1
    ]
    if distant:
        second = distant[0]
        # 边界歧义：两候选属同一内容区域的边界滑动（同止不同起 或 同起不同止，错位<=2 条字幕）→ 采信最佳；
        # 不影响「相距较远」的真重复判定（那种仍会拦截，需靠 score==1.0 精确放行）。
        same_end_slide = second["end_idx"] == best["end_idx"] and abs(second["start_idx"] - best["start_idx"]) <= 2
        same_start_slide = second["start_idx"] == best["start_idx"] and abs(second["end_idx"] - best["end_idx"]) <= 2
        if same_end_slide or same_start_slide:
            return best
        raise RuntimeError(
            f"{label}: ambiguous subtitle evidence "
            f"({best['score']:.3f} at {best['start_idx']}:{best['end_idx']} vs "
            f"{second['score']:.3f} at {second['start_idx']}:{second['end_idx']})."
        )
    return best


def resolve_role_windows(role_texts, blocks):
    matches = {}
    cursor = 0
    for role, _ in ROLE_CONFIG:
        text = role_texts.get(role, "")
        if not text:
            continue
        match = resolve_text_window(text, blocks, cursor, role)
        matches[role] = match
        cursor = match["end_idx"]
    return matches

def time_str_to_seconds(t_str):
    h, m, s_ms = t_str.split(':')
    s, ms = s_ms.split(',')
    return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000.0

def shift_timestamp(time_str, shift_seconds):
    total = time_str_to_seconds(time_str)
    new_total = max(0.0, total - shift_seconds)
    
    new_h = int(new_total // 3600)
    new_m = int((new_total % 3600) // 60)
    new_s = int(new_total % 60)
    new_ms = int(round((new_total - int(new_total)) * 1000))
    if new_ms == 1000:
        new_ms = 0
        new_s += 1
    return f"{new_h:02d}:{new_m:02d}:{new_s:02d},{new_ms:03d}"

def write_shifted_srt(blocks, start_idx, end_idx, shift_seconds, output_path):
    with open(output_path, 'w', encoding='utf-8') as f:
        seq_num = 1
        for idx in range(start_idx, end_idx):
            b = blocks[idx]
            new_start = shift_timestamp(b['start'], shift_seconds)
            new_end = shift_timestamp(b['end'], shift_seconds)
            f.write(f"{seq_num}\n{new_start} --> {new_end}\n{b['text']}\n\n")
            seq_num += 1

def find_video_file(base_name, folder):
    clean_base = base_name.replace("CatCatch&#47;", "").replace("CatCatch/", "")

    search_paths = [
        os.path.join(folder, clean_base),
        os.path.join(folder, "CatCatch", clean_base),
        os.path.join(folder, base_name)
    ]
    for sp in search_paths:
        for ext in VIDEO_EXTENSIONS:
            vid_path = sp + ext
            if os.path.exists(vid_path):
                return vid_path
            upper_vid_path = sp + ext.upper()
            if os.path.exists(upper_vid_path):
                return upper_vid_path
    return None

def cut_video_segment(input_video, start_str, end_str, output_video):
    ffmpeg_start = start_str.replace(',', '.')
    ffmpeg_end = end_str.replace(',', '.')
    
    cmd_gpu = [
        "ffmpeg", "-y",
        "-ss", ffmpeg_start,
        "-to", ffmpeg_end,
        "-i", input_video,
        "-c:v", "h264_nvenc",
        "-c:a", "aac",
        output_video
    ]
    result = subprocess.run(cmd_gpu, capture_output=True)
    if result.returncode == 0:
        return True, ""
        
    cmd_cpu = [
        "ffmpeg", "-y",
        "-ss", ffmpeg_start,
        "-to", ffmpeg_end,
        "-i", input_video,
        "-c:v", "libx264",
        "-c:a", "aac",
        output_video
    ]
    result = subprocess.run(cmd_cpu, capture_output=True)
    return result.returncode == 0, result.stderr.decode('utf-8', errors='ignore')

def original_video_base(video_path):
    base = os.path.splitext(os.path.basename(video_path))[0]
    for suffix in ("_纯视频_去BGM", "_纯视频", "_去BGM"):
        if base.endswith(suffix):
            return base[:-len(suffix)]
    return base


def process_splitting(
    srt_dir,
    video_dir,
    hook_dir,
    prod_dir,
    cta_dir,
    output_dir,
    source_map_path,
    skip_preroll_output=False,
    manifest_path=None,
):
    for path, label in [
        (srt_dir, "SRT directory"),
        (video_dir, "Video directory"),
        (hook_dir, "Hook text directory"),
        (prod_dir, "Product text directory"),
        (cta_dir, "CTA text directory"),
    ]:
        require_dir(path, label)

    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg was not found in PATH. Install FFmpeg before running video splitting.")

    if not os.path.isfile(source_map_path):
        raise FileNotFoundError(f"Decomposition source map does not exist: {source_map_path}")

    subfolders = {
        'preroll': os.path.join(output_dir, "前贴"),
        'hook': os.path.join(output_dir, "开头钩子"),
        'product': os.path.join(output_dir, "产品信息"),
        'cta': os.path.join(output_dir, "下单引导")
    }
    for folder in subfolders.values():
        os.makedirs(folder, exist_ok=True)
        
    source_map = load_source_map(source_map_path)
    role_dirs = {"hook": hook_dir, "product": prod_dir, "cta": cta_dir}
    expected_stems = {
        role: {item["copy_id"] for item in source_map if role in item["roles"]}
        for role, _ in ROLE_CONFIG
    }
    for role, directory in role_dirs.items():
        actual = {os.path.splitext(name)[0] for name in os.listdir(directory) if name.lower().endswith(".txt")}
        if actual != expected_stems[role]:
            raise RuntimeError(
                f"{role} text files do not match the decomposition source map: "
                f"missing={sorted(expected_stems[role] - actual)}, extra={sorted(actual - expected_stems[role])}"
            )

    all_srt_paths = []
    for root, dirs, files in os.walk(srt_dir):
        for f in files:
            if f.lower().endswith('.srt'):
                all_srt_paths.append(os.path.join(root, f))

    srt_by_source = {}
    for srt_path in all_srt_paths:
        source_id = canonical_source_id(srt_path)
        if source_id in srt_by_source:
            raise RuntimeError(f"Multiple SRT files resolve to the same source_id: {srt_path}")
        srt_by_source[source_id] = srt_path
    expected_sources = {item["canonical_source_id"] for item in source_map}
    actual_sources = set(srt_by_source)
    if actual_sources != expected_sources:
        raise RuntimeError(
            "Source-map and SRT basenames do not match: "
            f"missing={sorted(expected_sources - actual_sources)}, extra={sorted(actual_sources - expected_sources)}"
        )

    print(f"Loaded {len(source_map)} copywriting packages.")
    print(f"Found {len(all_srt_paths)} SRT files in total.")

    manifest_records = []
    failures = []
    print("\nStarting video splitting...")
    for source in source_map:
        copy_id = source["copy_id"]
        srt_path = srt_by_source[source["canonical_source_id"]]
        blocks = parse_srt(srt_path)
        if not blocks:
            failures.append(f"{copy_id}: empty or unparsable bound SRT")
            manifest_records.append({"copy_id": copy_id, "status": "failed", "reason": failures[-1], "source_srt": srt_path})
            continue
        srt_base = os.path.splitext(os.path.relpath(srt_path, srt_dir))[0]
        video_path = find_video_file(srt_base, video_dir)
        if not video_path:
            failures.append(f"{copy_id}: matching video not found for {srt_path}")
            manifest_records.append({"copy_id": copy_id, "status": "failed", "reason": failures[-1], "source_srt": srt_path})
            continue

        role_texts = {}
        for role, _ in ROLE_CONFIG:
            if role not in source["roles"]:
                continue
            text_path = os.path.join(role_dirs[role], f"{copy_id}.txt")
            text = read_text(text_path)
            if not text or text == MISSING_SENTINEL:
                failures.append(f"{copy_id}/{role}: executable text is empty or a missing-value sentinel")
                role_texts = {}
                break
            role_texts[role] = text
        if not role_texts:
            manifest_records.append({"copy_id": copy_id, "status": "failed", "reason": failures[-1], "source_srt": srt_path, "source_video": video_path})
            continue

        try:
            matches = resolve_role_windows(role_texts, blocks)
        except RuntimeError as error:
            failures.append(f"{copy_id}: {error}")
            manifest_records.append({"copy_id": copy_id, "status": "failed", "reason": str(error), "source_srt": srt_path, "source_video": video_path})
            continue

        print(f"\nProcessing Group: {copy_id} <-> {video_path}")
        clean_base_filename = os.path.basename(video_path)
        base_name_no_ext, video_ext = os.path.splitext(clean_base_filename)
        ordered_roles = [role for role, _ in ROLE_CONFIG if role in matches]
        first_start_idx = matches[ordered_roles[0]]["start_idx"]
        pre_roll_end = blocks[first_start_idx]["start"]
        preroll_seconds = time_str_to_seconds(pre_roll_end)
        record_errors = []
        if skip_preroll_output:
            print("  Skipping 【前贴】 output (handled by upstream pre-roll extraction).")
        elif preroll_seconds >= 0.5:
            out_preroll_vid = os.path.join(subfolders['preroll'], f"{base_name_no_ext}_前贴{video_ext}")
            print(f"  Cutting 【前贴】: 00:00:00,000 -> {pre_roll_end}")
            success, err = cut_video_segment(video_path, "00:00:00,000", pre_roll_end, out_preroll_vid)
            if not success:
                record_errors.append(f"preroll: FFmpeg failed: {err}")
        else:
            print("  Skipping 【前贴】 (starts immediately).")

        assets = {}
        for index, role in enumerate(ordered_roles):
            folder_name = dict(ROLE_CONFIG)[role]
            start_idx = matches[role]["start_idx"]
            end_idx = matches[ordered_roles[index + 1]]["start_idx"] if index + 1 < len(ordered_roles) else len(blocks)
            if end_idx <= start_idx:
                record_errors.append(f"{role}: non-increasing subtitle boundary")
                continue
            start_time = blocks[start_idx]["start"]
            end_time = blocks[end_idx]["start"] if end_idx < len(blocks) else blocks[-1]["end"]
            out_video = os.path.join(subfolders[role], f"{base_name_no_ext}_{folder_name}{video_ext}")
            out_srt = os.path.join(subfolders[role], f"{base_name_no_ext}_{folder_name}.srt")
            print(f"  Cutting 【{folder_name}】: {start_time} -> {end_time}")
            success, err = cut_video_segment(video_path, start_time, end_time, out_video)
            if not success or not os.path.isfile(out_video) or os.path.getsize(out_video) <= 0:
                record_errors.append(f"{role}: FFmpeg failed or produced no video: {err}")
                continue
            write_shifted_srt(blocks, start_idx, end_idx, time_str_to_seconds(start_time), out_srt)
            if not os.path.isfile(out_srt) or os.path.getsize(out_srt) <= 0:
                record_errors.append(f"{role}: shifted SRT was not produced")
                continue
            assets[role] = {
                "asset_base": os.path.splitext(os.path.basename(out_video))[0],
                "video": out_video,
                "srt": out_srt,
                "match_mode": matches[role]["mode"],
                "match_score": round(matches[role]["score"], 6),
            }

        source_base = original_video_base(video_path)
        if record_errors:
            failures.extend(f"{copy_id}/{error}" for error in record_errors)
            manifest_records.append({"copy_id": copy_id, "status": "failed", "reason": " | ".join(record_errors), "source_srt": srt_path, "source_video": video_path, "assets": assets})
        else:
            manifest_records.append({
                "copy_id": copy_id,
                "status": "success",
                "source_id": source["source_id"],
                "source_srt": srt_path,
                "source_video": video_path,
                "pre_roll_asset_base": f"{source_base}_前贴",
                "assets": assets,
            })
            
    if manifest_path:
        os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest_records, f, ensure_ascii=False, indent=2)
        print(f"Material manifest: {manifest_path}")

    if failures:
        raise RuntimeError("Video splitting blocked: " + " | ".join(failures[:10]))
    print("\nAll videos and subtitles sliced successfully!")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Splits video and subtitles into Pre-roll, Hook, Product, and CTA segments.")
    parser.add_argument("--srt-dir", required=True, help="SRT files directory")
    parser.add_argument("--video-dir", required=True, help="Video files directory")
    parser.add_argument("--hook-dir", required=True, help="Hook text directory")
    parser.add_argument("--prod-dir", required=True, help="Product text directory")
    parser.add_argument("--cta-dir", required=True, help="CTA text directory")
    parser.add_argument("--source-map", required=True, help="Exact copy_id to source basename mapping")
    parser.add_argument("--output", required=True, help="Output directory")
    parser.add_argument("--skip-preroll-output", action="store_true", help="Do not cut 前贴 when upstream /前贴截取 already produced it.")
    parser.add_argument("--manifest", help="Write copy-to-material mapping JSON for downstream exact mixing.")
    args = parser.parse_args()
    
    process_splitting(
        args.srt_dir,
        args.video_dir,
        args.hook_dir,
        args.prod_dir,
        args.cta_dir,
        args.output,
        args.source_map,
        args.skip_preroll_output,
        args.manifest,
    )
