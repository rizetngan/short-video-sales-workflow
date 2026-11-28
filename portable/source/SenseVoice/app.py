import os
import subprocess
import tempfile
import gradio as gr
from funasr import AutoModel
from funasr.utils.postprocess_utils import rich_transcription_postprocess

# 全局模型变量，懒加载以加快启动速度
GLOBAL_MODEL = None
GLOBAL_DIARIZATION = None

def load_model(enable_diarization=False):
    global GLOBAL_MODEL, GLOBAL_DIARIZATION
    # 如果模型已经加载且配置一致，直接返回
    if GLOBAL_MODEL is not None and GLOBAL_DIARIZATION == enable_diarization:
        return GLOBAL_MODEL
    
    print(f"正在加载 SenseVoice 模型 (Diarization={enable_diarization})...")
    if enable_diarization:
        model = AutoModel(
            model="iic/SenseVoiceSmall",
            vad_model="fsmn-vad",
            vad_kwargs={"max_single_segment_time": 30000},
            spk_model="cam++",
            device="cuda:0"
        )
    else:
        model = AutoModel(
            model="iic/SenseVoiceSmall",
            vad_model="fsmn-vad",
            vad_kwargs={"max_single_segment_time": 30000},
            device="cuda:0"
        )
    GLOBAL_MODEL = model
    GLOBAL_DIARIZATION = enable_diarization
    return model

def ms_to_srt_time(ms):
    s, ms = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def join_words(word_list):
    text = ""
    for w in word_list:
        if text and text[-1].isalnum() and w[0].isalnum():
            if text[-1].isascii() and w[0].isascii():
                text += " "
        text += w
    return text

def reconstruct_sentence_info(words, timestamps):
    sentence_info = []
    current_words = []
    start_time = None
    
    sentence_enders = {'。', '？', '！', '!', '?', ';', '；', '\n', '，', ','}
    
    for word, ts in zip(words, timestamps):
        if not ts:
            continue
        if start_time is None:
            start_time = ts[0]
            
        current_words.append(word)
        end_time = ts[1]
        
        is_ender = any(ender in word for ender in sentence_enders)
        if is_ender or len(current_words) >= 18:
            sentence_text = join_words(current_words).strip()
            if sentence_text:
                sentence_info.append({
                    'start': start_time,
                    'end': end_time,
                    'sentence': sentence_text
                })
            current_words = []
            start_time = None
            
    if current_words:
        sentence_text = join_words(current_words).strip()
        if sentence_text:
            sentence_info.append({
                'start': start_time,
                'end': end_time,
                'sentence': sentence_text
            })
            
    return sentence_info

def extract_audio_from_video(video_path):
    temp_dir = tempfile.gettempdir()
    output_audio_path = os.path.join(temp_dir, "extracted_audio.wav")
    if os.path.exists(output_audio_path):
        try:
            os.remove(output_audio_path)
        except Exception:
            pass
            
    # 使用 ffmpeg 提取 16kHz 单声道 16bit PCM WAV
    cmd = [
        "ffmpeg", "-y", "-i", video_path,
        "-vn", "-acodec", "pcm_s16le",
        "-ar", "16000", "-ac", "1",
        output_audio_path
    ]
    print(f"运行 FFmpeg 提取音频: {' '.join(cmd)}")
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise Exception(f"FFmpeg 提取音频失败: {result.stderr.decode('utf-8', errors='ignore')}")
    return output_audio_path

def format_srt_content(sentence_info, keep_tags=False, include_speaker=False):
    srt_lines = []
    for i, seg in enumerate(sentence_info, 1):
        start_ms = seg.get('start', 0)
        end_ms = seg.get('end', 0)
        text = seg.get('text', seg.get('sentence', ''))
        
        if not keep_tags:
            text = rich_transcription_postprocess(text)
            
        spk = seg.get('spk', None)
        if include_speaker and spk is not None:
            text = f"[说话人 {spk}]: {text}"
            
        start_time = ms_to_srt_time(start_ms)
        end_time = ms_to_srt_time(end_ms)
        srt_lines.append(f"{i}\n{start_time} --> {end_time}\n{text}\n")
    return "\n".join(srt_lines)

def format_txt_content(sentence_info, keep_tags=False, include_speaker=False, include_timestamps=False):
    txt_lines = []
    for seg in sentence_info:
        text = seg.get('text', seg.get('sentence', ''))
        if not keep_tags:
            text = rich_transcription_postprocess(text)
            
        spk = seg.get('spk', None)
        spk_prefix = f"[说话人 {spk}]: " if (include_speaker and spk is not None) else ""
        
        if include_timestamps:
            start_time = ms_to_srt_time(seg.get('start', 0))
            txt_lines.append(f"[{start_time}] {spk_prefix}{text}")
        else:
            txt_lines.append(f"{spk_prefix}{text}")
    return "\n".join(txt_lines)

def transcribe(files, language, keep_tags, enable_diarization, include_speaker, custom_dir, export_formats):
    if not files:
        return "请先上传音视频文件！", None, None, None, None, None, gr.CheckboxGroup(choices=[], value=[]), [], []
        
    if not export_formats:
        return "请至少选择一种导出格式！", None, None, None, None, None, gr.CheckboxGroup(choices=[], value=[]), [], []
        
    if not isinstance(files, list):
        files = [files]
        
    plain_text_parts = []
    timestamp_text_parts = []
    srt_content_parts = []
    
    txt_output_files = []
    ts_output_files = []
    srt_output_files = []
    individual_files = []
    
    temp_dir = tempfile.gettempdir()
    
    # 检查并配置本地自定义保存路径
    save_to_local = False
    custom_save_path = ""
    if custom_dir and custom_dir.strip():
        custom_save_path = custom_dir.strip()
        try:
            os.makedirs(custom_save_path, exist_ok=True)
            save_to_local = True
            gr.Info(f"启用本地直接保存，文件将同步写入: {custom_save_path}")
        except Exception as e:
            gr.Warning(f"自定义保存目录创建失败: {str(e)}")
    
    # 获取所有的输入文件路径
    file_paths = []
    for f in files:
        path = f if isinstance(f, str) else getattr(f, "name", None)
        if path and os.path.exists(path):
            file_paths.append(path)
            
    if not file_paths:
        return "未找到有效的输入文件！", None, None, None, None, None, gr.CheckboxGroup(choices=[], value=[]), [], []
        
    gr.Info(f"开始批量处理 {len(file_paths)} 个文件...")
    
    for idx, path in enumerate(file_paths, 1):
        filename = os.path.basename(path)
        base_name, ext = os.path.splitext(filename)
        
        # 1. 提取音频 (如果是视频)
        is_video = ext.lower() in ['.mp4', '.mkv', '.avi', '.mov', '.flv', '.wmv']
        work_path = path
        if is_video:
            gr.Info(f"[{idx}/{len(file_paths)}] 正在提取视频音频: {filename}")
            try:
                # 独立生成临时音频路径，防止同名冲突
                work_path = os.path.join(temp_dir, f"temp_audio_{idx}_{base_name}.wav")
                if os.path.exists(work_path):
                    try:
                        os.remove(work_path)
                    except Exception:
                        pass
                cmd = [
                    "ffmpeg", "-y", "-i", path,
                    "-vn", "-acodec", "pcm_s16le",
                    "-ar", "16000", "-ac", "1",
                    work_path
                ]
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                plain_text_parts.append(f"=== {filename} ===\n提取音频失败: {str(e)}\n")
                continue
                
        # 2. 运行模型转录
        gr.Info(f"[{idx}/{len(file_paths)}] 正在语音识别: {filename}")
        try:
            model = load_model(enable_diarization)
            res = model.generate(
                input=work_path,
                cache={},
                language=language,
                use_itn=True,
                batch_size_s=60,
                output_timestamp=True
            )
            
            if not res or len(res) == 0:
                plain_text_parts.append(f"=== {filename} ===\n未识别到内容。\n")
                continue
                
            if enable_diarization:
                sentence_info = res[0].get('sentence_info', [])
            else:
                words = res[0].get('words', [])
                timestamps = res[0].get('timestamp', [])
                sentence_info = reconstruct_sentence_info(words, timestamps)
                if not sentence_info:
                    raw_text = res[0].get('text', '')
                    if raw_text:
                        sentence_info = [{'start': 0, 'end': 0, 'sentence': raw_text}]
            
            # 根据选择的导出格式生成结果并写入文件
            if "txt" in export_formats:
                file_plain = format_txt_content(sentence_info, keep_tags, include_speaker, include_timestamps=False)
                plain_text_parts.append(f"=== [{idx}/{len(file_paths)}] {filename} ===\n{file_plain}\n")
                
                txt_out_path = os.path.join(temp_dir, f"{base_name}.txt")
                with open(txt_out_path, "w", encoding="utf-8") as f:
                    f.write(file_plain)
                txt_output_files.append(txt_out_path)
                individual_files.append(txt_out_path)
                
                if save_to_local:
                    local_txt_path = os.path.join(custom_save_path, f"{base_name}.txt")
                    with open(local_txt_path, "w", encoding="utf-8") as f:
                        f.write(file_plain)
                        
            if "ts" in export_formats:
                file_timestamp = format_txt_content(sentence_info, keep_tags, include_speaker, include_timestamps=True)
                timestamp_text_parts.append(f"=== [{idx}/{len(file_paths)}] {filename} ===\n{file_timestamp}\n")
                
                ts_out_path = os.path.join(temp_dir, f"{base_name}_timestamp.txt")
                with open(ts_out_path, "w", encoding="utf-8") as f:
                    f.write(file_timestamp)
                ts_output_files.append(ts_out_path)
                individual_files.append(ts_out_path)
                
                if save_to_local:
                    local_ts_path = os.path.join(custom_save_path, f"{base_name}_timestamp.txt")
                    with open(local_ts_path, "w", encoding="utf-8") as f:
                        f.write(file_timestamp)
                        
            if "srt" in export_formats:
                file_srt = format_srt_content(sentence_info, keep_tags, include_speaker)
                srt_content_parts.append(f"=== [{idx}/{len(file_paths)}] {filename} ===\n{file_srt}\n")
                
                srt_out_path = os.path.join(temp_dir, f"{base_name}.srt")
                with open(srt_out_path, "w", encoding="utf-8") as f:
                    f.write(file_srt)
                srt_output_files.append(srt_out_path)
                individual_files.append(srt_out_path)
                
                if save_to_local:
                    local_srt_path = os.path.join(custom_save_path, f"{base_name}.srt")
                    with open(local_srt_path, "w", encoding="utf-8") as f:
                        f.write(file_srt)
            
            # 清理临时视频音频文件
            if is_video and os.path.exists(work_path):
                try:
                    os.remove(work_path)
                except Exception:
                    pass
                
        except Exception as e:
            import traceback
            traceback.print_exc()
            plain_text_parts.append(f"=== {filename} ===\n转录失败: {str(e)}\n")
            
    # 打包压缩包
    import zipfile
    
    # 1. 打包纯文本 TXT
    if "txt" in export_formats and txt_output_files:
        txt_zip_path = os.path.join(temp_dir, "SenseVoice_Plain_TXT_Results.zip")
        try:
            with zipfile.ZipFile(txt_zip_path, 'w') as zipf:
                for out_f in txt_output_files:
                    zipf.write(out_f, os.path.basename(out_f))
            txt_output_files.insert(0, txt_zip_path)
        except Exception as e:
            print(f"TXT ZIP 打包失败: {e}")
            
    # 2. 打包带时间戳 TXT
    if "ts" in export_formats and ts_output_files:
        ts_zip_path = os.path.join(temp_dir, "SenseVoice_Timestamp_TXT_Results.zip")
        try:
            with zipfile.ZipFile(ts_zip_path, 'w') as zipf:
                for out_f in ts_output_files:
                    zipf.write(out_f, os.path.basename(out_f))
            ts_output_files.insert(0, ts_zip_path)
        except Exception as e:
            print(f"Timestamp ZIP 打包失败: {e}")
            
    # 3. 打包 SRT 字幕
    if "srt" in export_formats and srt_output_files:
        srt_zip_path = os.path.join(temp_dir, "SenseVoice_SRT_Results.zip")
        try:
            with zipfile.ZipFile(srt_zip_path, 'w') as zipf:
                for out_f in srt_output_files:
                    zipf.write(out_f, os.path.basename(out_f))
            srt_output_files.insert(0, srt_zip_path)
        except Exception as e:
            print(f"SRT ZIP 打包失败: {e}")
            
    plain_final = "\n\n".join(plain_text_parts) if "txt" in export_formats else "(未选择导出纯文本格式)"
    ts_final = "\n\n".join(timestamp_text_parts) if "ts" in export_formats else "(未选择导出带时间戳文本格式)"
    srt_final = "\n\n".join(srt_content_parts) if "srt" in export_formats else "(未选择导出 SRT 字幕格式)"
    
    # 在最前端展示的框里增加保存本地成功的醒目提示
    if save_to_local:
        save_success_tip = f"\n\n==================================================\n✨ 提示：所有独立的文本及字幕文件已同步直接写入电脑本地目录:\n📂 {custom_save_path}\n=================================================="
        plain_final += save_success_tip
        ts_final += save_success_tip
        srt_final += save_success_tip
        
    filenames = [os.path.basename(p) for p in individual_files]
        
    return (
        plain_final,
        ts_final,
        srt_final,
        txt_output_files if txt_output_files else None,
        ts_output_files if ts_output_files else None,
        srt_output_files if srt_output_files else None,
        gr.CheckboxGroup(choices=filenames, value=filenames),
        filenames,
        individual_files
    )

def select_directory():
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        dir_path = filedialog.askdirectory()
        root.destroy()
        return dir_path
    except Exception as e:
        print(f"Error opening directory dialog: {e}")
        return ""

def select_all_files(filenames):
    return filenames

def clear_all_files():
    return []

def download_selected(selected_filenames, all_file_paths):
    if not selected_filenames or not all_file_paths:
        return None
    temp_dir = tempfile.gettempdir()
    zip_path = os.path.join(temp_dir, "SenseVoice_Selected_Results.zip")
    import zipfile
    try:
        with zipfile.ZipFile(zip_path, 'w') as zipf:
            for filepath in all_file_paths:
                filename = os.path.basename(filepath)
                if filename in selected_filenames:
                    zipf.write(filepath, filename)
        return zip_path
    except Exception as e:
        gr.Warning(f"打包失败: {str(e)}")
        return None

def copy_selected_to_local(selected_filenames, all_file_paths, custom_dir):
    if not custom_dir or not custom_dir.strip():
        return "请先在左侧输入电脑本地直接保存路径！"
    if not selected_filenames or not all_file_paths:
        return "没有选中的文件！"
    custom_dir = custom_dir.strip()
    try:
        os.makedirs(custom_dir, exist_ok=True)
        copied_count = 0
        import shutil
        for filepath in all_file_paths:
            filename = os.path.basename(filepath)
            if filename in selected_filenames:
                dest = os.path.join(custom_dir, filename)
                shutil.copy(filepath, dest)
                copied_count += 1
        return f"成功复制 {copied_count} 个文件至: {custom_dir}"
    except Exception as e:
        return f"复制失败: {str(e)}"
 
# 创建 Gradio 界面
theme = gr.themes.Soft(
    primary_hue="blue",
    secondary_hue="slate",
    neutral_hue="gray",
)
 
with gr.Blocks(theme=theme, title="SenseVoice 本地音视频极速转文字") as demo:
    # 状态变量，用于记录本次转写产生的所有文件
    generated_filenames_state = gr.State([])
    generated_filepaths_state = gr.State([])

    gr.Markdown("""
    # 🎙️ SenseVoice 本地音视频极速转文字
    基于阿里巴巴开源的 **SenseVoiceSmall** 模型，在本地完成语音转写。
    *   **极速**：非自回归模型，速度比 Whisper 快 15 倍！
    *   **私密**：完全在您的本地显卡上运行，数据绝不上传，安全保密。
    *   **多功能**：支持音视频输入、说话人识别、语气标签保留、导出 SRT 字幕文件。
    """)
    
    with gr.Row():
        with gr.Column(scale=1):
            file_input = gr.File(label="上传音视频文件 (支持批量多选)", file_types=["audio", "video"], file_count="multiple")
            
            with gr.Group():
                language = gr.Dropdown(
                    choices=[("自动识别", "auto"), ("中文", "zh"), ("英文", "en"), ("粤语", "yue"), ("日语", "ja"), ("韩语", "ko")],
                    value="auto",
                    label="语种选择"
                )
                keep_tags = gr.Checkbox(
                    value=False,
                    label="保留情绪/音频事件标签 (例如 <|laughter|> 笑声、<|applause|> 掌声等)"
                )
                enable_diarization = gr.Checkbox(
                    value=False,
                    label="开启说话人识别 (区分不同发言人，首次运行会下载对应模型)"
                )
                include_speaker = gr.Checkbox(
                    value=False,
                    label="在文本及字幕中加入说话人前缀 (如 [说话人 1])"
                )
                
            with gr.Group():
                gr.Markdown("⚙️ **导出格式选择**")
                export_formats = gr.CheckboxGroup(
                    choices=[("纯文本 (.txt)", "txt"), ("带时间戳文本 (_timestamp.txt)", "ts"), ("SRT 字幕 (.srt)", "srt")],
                    value=["txt", "ts", "srt"],
                    show_label=False
                )
                
            with gr.Group():
                gr.Markdown("📂 **电脑本地直接保存路径 (可选)**")
                with gr.Row():
                    custom_dir = gr.Textbox(
                        show_label=False,
                        placeholder="文件将同步写入该电脑文件夹中",
                        value="",
                        scale=3
                    )
                    browse_btn = gr.Button("浏览 📁", scale=1)
                
            run_btn = gr.Button("开始转写 ⚡", variant="primary")
            
        with gr.Column(scale=2):
            with gr.Tabs():
                with gr.Tab("纯文本"):
                    text_output = gr.Textbox(label="转写结果 (纯文本)", buttons=["copy"], lines=15)
                    gr.Markdown("💡 **下载提示**：列表中首个文件 `SenseVoice_Plain_TXT_Results.zip` 已打包所有视频的**独立文本**（点击一键全选保存）；您也可以单独点击下载某个视频的独立 TXT 文件。")
                    txt_downloads = gr.File(label="下载纯文本文件（ZIP 压缩包及独立 TXT 文件）", file_count="multiple")
                with gr.Tab("带时间戳"):
                    timestamp_output = gr.Textbox(label="转写结果 (带时间戳)", buttons=["copy"], lines=15)
                    gr.Markdown("💡 **下载提示**：列表中首个文件 `SenseVoice_Timestamp_TXT_Results.zip` 已打包所有视频**带时间戳的独立文本**（点击一键全选保存）；您也可以单独点击下载某个视频的独立 TXT 文件。")
                    ts_downloads = gr.File(label="下载时间戳文本文件（ZIP 压缩包及独立 TXT 文件）", file_count="multiple")
                with gr.Tab("SRT 字幕"):
                    srt_output = gr.Textbox(label="SRT 字幕内容", buttons=["copy"], lines=15)
                    gr.Markdown("💡 **下载提示**：列表中首个文件 `SenseVoice_SRT_Results.zip` 已打包所有视频的**独立 SRT 字幕**（点击一键全选保存）；您也可以单独点击下载某个视频的独立 SRT 文件。")
                    srt_downloads = gr.File(label="下载 SRT 字幕文件（ZIP 压缩包及独立 SRT 文件）", file_count="multiple")
                with gr.Tab("批量下载与管理"):
                    gr.Markdown("### 📂 批量文件选择与下载")
                    gr.Markdown("您可以在下方勾选需要下载的独立文本（.txt）、带时间戳的文本或 SRT 字幕（.srt）文件，然后打包下载或复制到本地直接保存路径。")
                    with gr.Row():
                        select_all_btn = gr.Button("全选 ✅", size="sm")
                        clear_all_btn = gr.Button("清空 ❌", size="sm")
                    file_selector = gr.CheckboxGroup(
                        label="可供选择的生成文件",
                        choices=[],
                        value=[]
                    )
                    with gr.Row():
                        download_selected_btn = gr.Button("📦 打包下载选中文件", variant="primary")
                        copy_selected_btn = gr.Button("📂 复制选中文件到本地直接保存路径", variant="secondary")
                    selected_download_file = gr.File(label="已打包文件下载 (ZIP)")
                    copy_status = gr.Textbox(label="复制状态", interactive=False)
                    
    # 浏览选择本地文件夹
    browse_btn.click(
        fn=select_directory,
        outputs=[custom_dir]
    )

    # 运行转写绑定
    run_btn.click(
        fn=transcribe,
        inputs=[file_input, language, keep_tags, enable_diarization, include_speaker, custom_dir, export_formats],
        outputs=[
            text_output, timestamp_output, srt_output, 
            txt_downloads, ts_downloads, srt_downloads,
            file_selector, generated_filenames_state, generated_filepaths_state
        ]
    )

    # 批量管理与一键操作绑定
    select_all_btn.click(
        fn=select_all_files,
        inputs=[generated_filenames_state],
        outputs=[file_selector]
    )
    
    clear_all_btn.click(
        fn=clear_all_files,
        outputs=[file_selector]
    )
    
    download_selected_btn.click(
        fn=download_selected,
        inputs=[file_selector, generated_filepaths_state],
        outputs=[selected_download_file]
    )
    
    copy_selected_btn.click(
        fn=copy_selected_to_local,
        inputs=[file_selector, generated_filepaths_state, custom_dir],
        outputs=[copy_status]
    )
 
if __name__ == "__main__":
    # 自动在浏览器中打开 WebUI
    demo.launch(inbrowser=True, server_port=7860)
