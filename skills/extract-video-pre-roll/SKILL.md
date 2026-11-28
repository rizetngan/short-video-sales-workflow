---
name: extract-video-pre-roll
description: Use when the user invokes "/前贴截取" or asks to extract/cut pre-roll, intro BGM, opening lyrics, or non-narration lead-in segments from videos by comparing matching .srt subtitles with a cleaned Word copywriting document. Works for batches of video + SRT files and outputs separate pre-roll video clips with FFmpeg.
---

# 前贴截取

Use this skill to locate the segment before the official spoken copy starts, then split each source into `前贴/` and `纯视频/`. The pure-video SRT is cut from the original SRT and timestamp-reset; it is not regenerated.

## Workflow

1. Confirm the input folder containing videos and matching `.srt` files, or separate subtitle/video folders.
2. Confirm the cleaned Word copywriting library `.docx`.
3. Use `scripts/extract_pre_roll.py` to process the batch.
4. Match each `.srt` file to a video with the same base filename.
5. Normalize Word copy and subtitle text by removing whitespace and punctuation.
6. Treat the first subtitle block that appears inside the cleaned Word copy as the official narration start.
7. Cut the video from `00:00:00.000` to that matched subtitle start time and save it to `前贴/`.
8. Cut the video from the matched subtitle start time to the end and save it to `纯视频/`.
9. Cut original SRT blocks from the matched subtitle start time onward, reset timestamps to `00:00:00,000`, and save it beside the pure video.

## Trigger

Use this skill immediately for:

- `/前贴截取`
- “截取前贴”
- “提取视频前贴”
- “把 BGM/歌词片头切出来”
- “根据字幕和清洗后的 Word 文案裁剪正式口播前的视频”

## Input Requirements

- Video files: `.mp4`, `.mkv`, `.avi`, `.mov`, `.flv`, or `.wmv`.
- Subtitle files: `.srt`, same base filename as the video.
- Word copy library: `.docx`, containing the cleaned official copywriting.
- FFmpeg must be available on `PATH`.

Example pair:

```text
投放管理 (29).mp4
投放管理 (29).srt
```

## Matching Rules

- Load all non-empty Word paragraphs except structural headings such as `一、...` and `（1）...`.
- Normalize both Word and subtitle text by removing spaces, line breaks, Chinese/English punctuation, and symbols.
- A subtitle block is considered official narration when its normalized text is a substring of the normalized Word library.
- The first official narration block start time becomes the pre-roll end time.

## Boundary Rules

- If official narration starts before `0.5s`, treat the video as having no pre-roll and skip output.
- If no subtitle block matches the Word copy, treat the whole video as pre-roll and copy it to the output folder with the `【前贴】` prefix.
- If a matching `.srt` has no matching video file, skip it and report the missing pair.
- Do not modify source videos, subtitles, or the Word document.

## Script

Run:

```powershell
python skills\extract-video-pre-roll\scripts\extract_pre_roll.py --input "E:\path\videos" --word "E:\path\clean-copy.docx" --preroll-output "E:\path\前贴" --pure-output "E:\path\纯视频"
```

Use separate folders when subtitles and videos are not colocated:

```powershell
python skills\extract-video-pre-roll\scripts\extract_pre_roll.py --srt-dir "E:\path\srt" --video-dir "E:\path\videos" --word "E:\path\clean-copy.docx" --preroll-output "E:\path\前贴" --pure-output "E:\path\纯视频"
```

If `--output` is omitted, outputs are written beside the source videos.
