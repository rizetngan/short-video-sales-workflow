import os
import re
import argparse
import subprocess
import difflib
import docx
import random

VIDEO_EXTENSIONS = ('.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv')
AUDIO_EXTENSIONS = ('.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg')

def clean_text(text):
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", text)).lower()

def parse_srt(srt_path):
    content = ""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            with open(srt_path, 'r', encoding=encoding) as f:
                content = f.read()
            if content.strip():
                break
        except UnicodeDecodeError:
            continue
    content = content.replace('\r\n', '\n').strip() + '\n'
    pattern = re.compile(r'(\d+)\n(\d{2}:\d{2}:\d{2},\d{3}) --> (\d{2}:\d{2}:\d{2},\d{3})\n((?:.|\n)*?)(?=\n\d+\n|\Z)')
    matches = pattern.findall(content)
    return [{
        'seq': m[0],
        'start': m[1],
        'end': m[2],
        'text': m[3].strip()
    } for m in matches]

def similarity_ratio(s1, s2):
    if not s1 or not s2:
        return 0.0
    return difflib.SequenceMatcher(None, s1, s2).ratio()

def get_video_duration(video_path):
    cmd = ["ffmpeg", "-i", video_path]
    res = subprocess.run(cmd, capture_output=True, text=True, errors='ignore')
    m = re.search(r'Duration:\s*(\d{2}:\d{2}:\d{2}\.\d{2})', res.stderr)
    if m:
        t_str = m.group(1)
        h, m, s = t_str.split(':')
        return int(h)*3600 + int(m)*60 + float(s)
    return 0.0

def time_str_to_seconds(t_str):
    h, m, s_ms = t_str.split(':')
    s, ms = s_ms.split(',')
    return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000.0

def shift_timestamp(time_str, shift_seconds):
    total = time_str_to_seconds(time_str)
    new_total = max(0.0, total + shift_seconds)
    new_h = int(new_total // 3600)
    new_m = int((new_total % 3600) // 60)
    new_s = int(new_total % 60)
    new_ms = int(round((new_total - int(new_total)) * 1000))
    if new_ms == 1000:
        new_ms = 0
        new_s += 1
    return f"{new_h:02d}:{new_m:02d}:{new_s:02d},{new_ms:03d}"

def load_copy_library(folder):
    data = []
    if not os.path.exists(folder):
        return data
    for root, dirs, files in os.walk(folder):
        for f in files:
            if f.lower().endswith('.srt'):
                path = os.path.join(root, f)
                blocks = parse_srt(path)
                combined = "".join([clean_text(b['text']) for b in blocks])
                if combined:
                    data.append({
                        'path': path,
                        'filename_no_ext': os.path.splitext(f)[0],
                        'clean_text': combined,
                        'blocks': blocks
                    })
    return data

def find_video_by_base(folder, filename_no_ext):
    if not os.path.exists(folder):
        return None
    target = filename_no_ext.lower()
    for name in os.listdir(folder):
        base, ext = os.path.splitext(name)
        if base.lower() == target and ext.lower() in VIDEO_EXTENSIONS:
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return path
    return None

def find_best_matching_segment(segment_text, library):
    seg_clean = clean_text(segment_text)
    best_match = None
    max_sim = 0.0
    for item in library:
        item_clean = item['clean_text']
        sim = similarity_ratio(seg_clean, item_clean)
        
        # Boost matching logic to handle substring alignments (e.g. combined segments)
        if len(item_clean) > 0 and len(seg_clean) > 0:
            matcher = difflib.SequenceMatcher(None, seg_clean, item_clean)
            match_len = matcher.find_longest_match(0, len(seg_clean), 0, len(item_clean)).size
            sub_sim = (match_len * 2.0) / (len(seg_clean) + len(item_clean))
            
            if item_clean in seg_clean or seg_clean in item_clean:
                overlap = min(len(item_clean), len(seg_clean)) / max(len(item_clean), len(seg_clean))
                sub_sim = max(sub_sim, 0.4 + 0.6 * overlap)
                
            sim = max(sim, sub_sim)
            
        if sim > max_sim:
            max_sim = sim
            best_match = item
    return best_match if max_sim > 0.3 else None

def parse_docx_remix(word_path):
    doc = docx.Document(word_path)
    recipes = []
    current_recipe = None
    
    # CTA keywords to detect segment splits in Word runs
    cta_keywords = ["左下角", "现在开始", "赶紧学起来", "带回去", "赶紧入手", "直接带回去", "入手"]
    
    for p in doc.paragraphs:
        txt = p.text.strip()
        if not txt:
            continue
            
        if re.match(r'^文案\s*\d+', txt):
            if current_recipe:
                recipes.append(current_recipe)
            current_recipe = {
                'copy_id': txt,
                'segments': []
            }
            continue
            
        if current_recipe is not None:
            for r in p.runs:
                r_txt = r.text.strip()
                if not r_txt:
                    continue
                
                is_bridge = False
                if r.font.color and r.font.color.rgb:
                    color_str = str(r.font.color.rgb)
                    if color_str == "0070C0":
                        is_bridge = True
                        
                if is_bridge:
                    current_recipe['segments'].append({
                        'text': r_txt,
                        'source_type': 'ai_bridge'
                    })
                else:
                    split_parts = [r_txt]
                    for kw in cta_keywords:
                        if kw in r_txt:
                            idx = r_txt.find(kw)
                            if idx > 0:
                                p1 = r_txt[:idx].strip()
                                p2 = r_txt[idx:].strip()
                                if p1 and p2:
                                    split_parts = [p1, p2]
                                    break
                    
                    for part in split_parts:
                        current_recipe['segments'].append({
                            'text': part,
                            'source_type': 'source_recombined'
                        })
                        
    if current_recipe:
        recipes.append(current_recipe)
    return recipes

def concat_videos_ffmpeg(video_paths, output_path):
    inputs = []
    scale_filters = ""
    concat_inputs = ""
    for idx, path in enumerate(video_paths):
        inputs.extend(["-i", path])
        scale_filters += f"[{idx}:v]scale=1080:1920,setsar=1[v{idx}];"
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", path],
            capture_output=True, text=True, errors="ignore"
        )
        if probe.returncode == 0 and probe.stdout.strip():
            audio_ref = f"[{idx}:a]"
        else:
            duration_probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
                capture_output=True, text=True, errors="ignore"
            )
            try:
                duration = max(0.1, float(duration_probe.stdout.strip()))
            except (TypeError, ValueError):
                duration = 0.1
            scale_filters += f"anullsrc=r=48000:cl=stereo,atrim=duration={duration:.3f},asetpts=PTS-STARTPTS[a{idx}];"
            audio_ref = f"[a{idx}]"
        concat_inputs += f"[v{idx}]{audio_ref}"
    
    filter_str = f"{scale_filters}{concat_inputs}concat=n={len(video_paths)}:v=1:a=1[v][a]"
    
    cmd_gpu = [
        "ffmpeg", "-y"
    ] + inputs + [
        "-filter_complex", filter_str,
        "-map", "[v]",
        "-map", "[a]",
        "-c:v", "h264_nvenc",
        "-c:a", "aac",
        output_path
    ]
    result = subprocess.run(cmd_gpu, capture_output=True)
    if result.returncode == 0:
        return True, ""
        
    cmd_cpu = [
        "ffmpeg", "-y"
    ] + inputs + [
        "-filter_complex", filter_str,
        "-map", "[v]",
        "-map", "[a]",
        "-c:v", "libx264",
        "-c:a", "aac",
        output_path
    ]
    result = subprocess.run(cmd_cpu, capture_output=True)
    return result.returncode == 0, result.stderr.decode('utf-8', errors='ignore')

def write_merged_srt(blocks, output_path):
    with open(output_path, 'w', encoding='utf-8') as f:
        for idx, block in enumerate(blocks, 1):
            f.write(f"{idx}\n{block['start']} --> {block['end']}\n{block['text']}\n\n")

def choose_random_bgm(bgm_dir):
    bgms = [
        os.path.join(bgm_dir, f)
        for f in os.listdir(bgm_dir)
        if os.path.isfile(os.path.join(bgm_dir, f)) and os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS
    ] if bgm_dir and os.path.exists(bgm_dir) else []
    if not bgms:
        raise RuntimeError(f"BGM folder is missing or empty: {bgm_dir}")
    return random.choice(bgms)

def mix_bgm_after_preroll(input_video, bgm_dir, output_video, preroll_duration, fade_in=1.0, fade_out=1.5):
    bgm_file = choose_random_bgm(bgm_dir)
    total_duration = get_video_duration(input_video)
    post_duration = max(0.1, total_duration - preroll_duration)
    fade_out = min(fade_out, max(0.05, post_duration / 2))
    fade_out_start = max(0.0, post_duration - fade_out)
    delay_ms = max(0, int(round(preroll_duration * 1000)))
    filter_complex = (
        f"[1:a]atrim=0:{post_duration:.3f},asetpts=PTS-STARTPTS,"
        f"volume=-12dB,"
        f"afade=t=in:st=0:d={fade_in:.3f},"
        f"afade=t=out:st={fade_out_start:.3f}:d={fade_out:.3f},"
        f"adelay={delay_ms}|{delay_ms}[bgm];"
        f"[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=0[a]"
    )
    cmd = [
        "ffmpeg", "-y",
        "-i", input_video,
        "-stream_loop", "-1",
        "-i", bgm_file,
        "-filter_complex", filter_complex,
        "-map", "0:v:0",
        "-map", "[a]",
        "-c:v", "copy",
        "-c:a", "aac",
        "-shortest",
        output_video
    ]
    result = subprocess.run(cmd, capture_output=True)
    return result.returncode == 0, result.stderr.decode('utf-8', errors='ignore'), bgm_file

def check_duplication_limit(new_combo, existing_combos):
    # Returns (is_valid, matched_name, duplication_rate)
    # A combination is valid if its duplication rate with any existing combination is strictly less than 60% (0.60)
    new_set = set(new_combo)
    for name, combo in existing_combos:
        exist_set = set(combo)
        common = new_set.intersection(exist_set)
        rate = len(common) / max(len(new_set), len(exist_set))
        if rate >= 0.60:
            return False, name, rate
    return True, None, 0.0

def process_mixing(word_path, preroll_dir, hook_dir, bridge_dir, prod_dir, cta_dir, bgm_dir, output_dir, log_path):
    os.makedirs(output_dir, exist_ok=True)
    choose_random_bgm(bgm_dir)
    
    prerolls = []
    if os.path.exists(preroll_dir):
        prerolls = [
            os.path.join(preroll_dir, f)
            for f in os.listdir(preroll_dir)
            if os.path.splitext(f)[1].lower() in VIDEO_EXTENSIONS
        ]
        
    print("Loading material libraries...")
    libs = {
        'hook': load_copy_library(hook_dir),
        'product': load_copy_library(prod_dir),
        'cta': load_copy_library(cta_dir),
        'bridge': load_copy_library(bridge_dir)
    }
    
    print(f"  Hooks: {len(libs['hook'])} files loaded.")
    print(f"  Product Infos: {len(libs['product'])} files loaded.")
    print(f"  CTAs: {len(libs['cta'])} files loaded.")
    print(f"  Bridges: {len(libs['bridge'])} files loaded.")
    
    print(f"Parsing recipe Word file: {word_path}")
    recipes = parse_docx_remix(word_path)
    print(f"Parsed {len(recipes)} recipes from Word.")
    
    # Read log file and reconstruct existing combinations
    # mix_log.txt format: Segment1 + Segment2 + ...
    existing_combos = []
    if os.path.exists(log_path):
        with open(log_path, 'r', encoding='utf-8') as f:
            for idx, line in enumerate(f, 1):
                line_str = line.strip()
                if line_str:
                    segments = [s.strip() for s in line_str.split(" + ")]
                    existing_combos.append((f"历史成片_#{idx}", segments))
                    
    N_H = len(libs['hook'])
    N_P = len(libs['product'])
    N_C = len(libs['cta'])
    N_B = len(libs['bridge'])
    N_H_pr = len(prerolls)
    
    N_H_eff = N_H + N_H_pr
    total_theoretical = N_H_eff * N_P * N_C * N_B
    if not all([N_H, N_P, N_C, N_B]):
        print("[Warning] One or more material libraries are empty. Matching may fail.")
    
    generated_count = 0
    skipped_count = 0
    
    for r in recipes:
        copy_id = r['copy_id']
        copy_id_clean = copy_id.replace(" ", "_")
        
        matched_segments = []
        possible = True
        
        for seg in r['segments']:
            text = seg['text']
            stype = seg['source_type']
            
            match = None
            matched_folder = ""
            if stype == 'ai_bridge':
                match = find_best_matching_segment(text, libs['bridge'])
                matched_folder = bridge_dir
            else:
                match_h = find_best_matching_segment(text, libs['hook'])
                match_p = find_best_matching_segment(text, libs['product'])
                match_c = find_best_matching_segment(text, libs['cta'])
                
                sims = [(similarity_ratio(clean_text(text), item['clean_text']) if item else 0.0, item, f) 
                        for item, f in [(match_h, hook_dir), (match_p, prod_dir), (match_c, cta_dir)]]
                sims.sort(reverse=True, key=lambda x: x[0])
                if sims[0][0] > 0.3:
                    match = sims[0][1]
                    matched_folder = sims[0][2]
                    
            if not match:
                print(f"[Warning] Could not match text segment in any folder: \"{text[:30]}...\" (Recipe: {copy_id})")
                possible = False
                break
                
            matched_segments.append({
                'folder': matched_folder,
                'filename_no_ext': match['filename_no_ext'],
                'blocks': match['blocks']
            })
            
        if not possible:
            print(f"Skipping recipe {copy_id} due to missing materials.")
            continue
            
        hook_segment_idx = None
        for idx, seg in enumerate(matched_segments):
            if seg['folder'] == hook_dir:
                hook_segment_idx = idx
                break
                
        # Resolve Pre-roll (Only ONE output video per recipe):
        # We always check if a specific pre-roll exists first.
        # If not, we randomly pick one from the general pool to include it, ensuring all videos are 5 segments
        # to maximize structure uniformity.
        preroll_video_path = None
        preroll_name = ""
        
        if len(prerolls) > 0 and hook_segment_idx is not None:
            hook_file_base = matched_segments[hook_segment_idx]['filename_no_ext']
            orig_name = hook_file_base.replace("_开头钩子", "")
            preroll_vid = os.path.join(preroll_dir, f"{orig_name}_前贴.mp4")
            
            if os.path.exists(preroll_vid):
                preroll_video_path = preroll_vid
                preroll_name = f"{orig_name}_前贴"
            else:
                preroll_video_path = random.choice(prerolls)
                preroll_name = os.path.splitext(os.path.basename(preroll_video_path))[0]
                
        # Build signature list
        seg_signatures = []
        if preroll_name:
            seg_signatures.append(preroll_name)
        for seg in matched_segments:
            seg_signatures.append(seg['filename_no_ext'])
        signature = " + ".join(seg_signatures)
        
        # 5. Fuzzy Duplication Check (< 60% overlap)
        is_valid_mix, dup_match_name, dup_rate = check_duplication_limit(seg_signatures, existing_combos)
        if not is_valid_mix:
            print(f"  [Skipped] Duplication Rate too high ({dup_rate * 100:.1f}%) with {dup_match_name} (limit: 60%).")
            print(f"            Signature: {signature}")
            skipped_count += 1
            continue
            
        print(f"\nMixing {copy_id_clean}...")
        print(f"  Signature: {signature}")
        
        video_paths = []
        if preroll_video_path:
            video_paths.append(preroll_video_path)
            
        srt_blocks_merged = []
        current_duration_accum = 0.0
        
        if preroll_video_path:
            pr_duration = get_video_duration(preroll_video_path)
            current_duration_accum += pr_duration
        else:
            pr_duration = 0.0
            
        for seg in matched_segments:
            seg_vid = find_video_by_base(seg['folder'], seg['filename_no_ext'])
            if not seg_vid:
                print(f"  [Error] Matched SRT but missing matching video: {seg['filename_no_ext']} in {seg['folder']}")
                possible = False
                break
            video_paths.append(seg_vid)
            
            seg_srt_path = os.path.join(seg['folder'], seg['filename_no_ext'] + ".srt")
            if os.path.exists(seg_srt_path):
                blocks = parse_srt(seg_srt_path)
                for b in blocks:
                    shifted_start = shift_timestamp(b['start'], current_duration_accum)
                    shifted_end = shift_timestamp(b['end'], current_duration_accum)
                    srt_blocks_merged.append({
                        'start': shifted_start,
                        'end': shifted_end,
                        'text': b['text']
                    })
                    
            current_duration_accum += get_video_duration(seg_vid)
        
        if not possible:
            print(f"Skipping recipe {copy_id} due to missing video files.")
            continue
            
        out_video_file = os.path.join(output_dir, f"{copy_id_clean}.mp4")
        temp_no_bgm_file = os.path.join(output_dir, f"{copy_id_clean}__no_bgm_tmp.mp4")
        success, err = concat_videos_ffmpeg(video_paths, temp_no_bgm_file)
        
        if success:
            bgm_success, bgm_err, bgm_file = mix_bgm_after_preroll(temp_no_bgm_file, bgm_dir, out_video_file, pr_duration)
            if os.path.exists(temp_no_bgm_file):
                try:
                    os.remove(temp_no_bgm_file)
                except OSError:
                    pass
            if not bgm_success:
                print(f"  [Error] BGM mixing failed: {bgm_err}")
                continue

            print(f"  [Success] Generated mixed video: {out_video_file}")
            print(f"  [BGM] {bgm_file} (-12dB, fade in/out, starts after pre-roll)")
            with open(log_path, 'a', encoding='utf-8') as lf:
                lf.write(signature + f" + BGM:{os.path.splitext(os.path.basename(bgm_file))[0]}\n")
            existing_combos.append((copy_id_clean, seg_signatures))
            generated_count += 1
        else:
            print(f"  [Error] FFmpeg video mixing failed: {err}")
            
    print(f"\nMixing run complete. Generated: {generated_count}, Skipped (high duplication / existed): {skipped_count}")
    
    print("\n================ 素材与混剪库存分析 ================")
    print(f"当前库存物料统计:")
    print(f"  - 开头钩子: {N_H} 个")
    print(f"  - 桥接视频: {N_B} 个")
    print(f"  - 产品信息: {N_P} 个")
    print(f"  - 下单引导: {N_C} 个")
    preroll_rate = (N_H_pr / N_H * 100.0) if N_H else 0.0
    print(f"  - 带有前贴: {N_H_pr} 个 (有效前贴概率: {preroll_rate:.1f}%)")
    print(f"当前混剪排重日志已用组合数: {len(existing_combos)} / 理论上限 {total_theoretical} 种组合")
    
    if generated_count == 0 and skipped_count > 0:
        print("\n[警告] 混剪停止！所有文配方中的组合均已被混剪，或由于重复度校验（低于 60%）被安全拦截。")
    print("====================================================")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Mix videos and subtitle tracks based on Word recipe scripts with automatic duplicates detection.")
    parser.add_argument("--word", required=True, help="Path to recombined Word file (.docx)")
    parser.add_argument("--preroll-dir", required=True, help="Directory containing pre-roll videos")
    parser.add_argument("--hook-dir", required=True, help="Directory containing Hook videos/srts")
    parser.add_argument("--bridge-dir", required=True, help="Directory containing Bridge videos/srts")
    parser.add_argument("--prod-dir", required=True, help="Directory containing Product Info videos/srts")
    parser.add_argument("--cta-dir", required=True, help="Directory containing CTA/下单引导 videos/srts")
    parser.add_argument("--bgm-dir", required=True, help="Directory containing BGM audio files")
    parser.add_argument("--output", required=True, help="Output directory for final remixed videos")
    parser.add_argument("--log-file", required=True, help="Path to mix log file")
    args = parser.parse_args()
    
    process_mixing(args.word, args.preroll_dir, args.hook_dir, args.bridge_dir, args.prod_dir, args.cta_dir, args.bgm_dir, args.output, args.log_file)
