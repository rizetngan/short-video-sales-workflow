---
name: video-splitter
description: Use when splitting short-video source files and matching SRT subtitles into pre-roll, hook, product-info, and CTA segments; triggered by /视频拆分, /视频切片, /视频拆条, video-splitter, SRT切片, 字幕归零, or 按文案结构裁剪视频.
---

# Video Splitter

## Overview

This skill splits batches of videos and matching `.srt` subtitle files into four structural segments:

- `前贴`: from video start to the first matched hook subtitle; no subtitle file is generated.
- `开头钩子`: hook/opening copy.
- `产品信息`: product explanation or selling-point copy.
- `下单引导`: CTA / conversion copy.

For each spoken segment, the generated `.srt` timestamps are reset so the clipped video starts at `00:00:00,000`.

## When To Use

Use this skill when the user wants to:

- split videos by copywriting structure;
- cut SRT files into hook/product/CTA subtitle files;
- reset subtitle timestamps after video clipping;
- batch-process folders of videos, SRT files, and split copy text;
- split many similar scripts after an exact `source_id`/basename binding has been established.

Do not use it for manual video editing, scene detection, silence-based splitting, or subtitle translation.

## Required Input Layout

Prepare the video/SRT folders, role text folders, and the decomposition source map:

```text
SRT folder/
  文案001.srt
  文案002.srt

Video folder/
  文案001.mp4
  文案002.mp4

Split copy folder/
  开头钩子/
    文案001.txt
    文案002.txt
  产品信息/
    文案001.txt
    文案002.txt
  下单引导/
    文案001.txt
    文案002.txt

文案拆解来源映射.json
```

`文案拆解来源映射.json` is the only authority that binds each `copy_id` to its source basename and declares which roles truly exist. Missing roles have no TXT file. The script rejects cross-source guessing.

## Command

This stage is Controller-owned. The equivalent inspected command is:

```powershell
& $ControllerPython -B scripts/split_video.py --srt-dir "<ProjectRoot>\工作区\.cache\纯视频_去BGM" --video-dir "<ProjectRoot>\工作区\.cache\纯视频_去BGM" --hook-dir "<ProjectRoot>\素材\开头钩子" --prod-dir "<ProjectRoot>\素材\产品信息" --cta-dir "<ProjectRoot>\素材\下单引导" --source-map "<ProjectRoot>\工作区\文案拆解来源映射.json" --output "<ProjectRoot>\素材" --skip-preroll-output --manifest "<ProjectRoot>\工作区\视频切片素材映射.json"
```

## Output

The output folder contains:

```text
拆分结果/
  前贴/
    原文件名_前贴.mp4
  开头钩子/
    原文件名_开头钩子.mp4
    原文件名_开头钩子.srt
  产品信息/
    原文件名_产品信息.mp4
    原文件名_产品信息.srt
  下单引导/
    原文件名_下单引导.mp4
    原文件名_下单引导.srt
```

## How It Works

1. Read split copy text from `开头钩子`, `产品信息`, and `下单引导`.
2. Parse all SRT blocks and normalize text by removing punctuation, whitespace, and emoji.
3. Bind each copy package to one SRT/video by exact normalized source basename.
4. Within that SRT only, locate Hook/product/CTA in time order. Exact text wins; ASR typos may use one unique high-confidence match across consecutive subtitle blocks.
5. Reject low-confidence matches, distant competing candidates, missing boundaries, or non-increasing role order. No percentage/time fallback is allowed.
6. Cut video segments with `ffmpeg`.
7. Write shifted SRT files and report success only when every declared role produced a non-empty video/SRT pair.

## Requirements

- 项目正式 Controller Python（Python 3.11）。
- `ffmpeg` available in `PATH`.
- SRT files encoded as UTF-8 or GBK.
- Video and SRT basenames must match after the standard `_纯视频_去BGM` suffix is removed.

## Common Mistakes

| Symptom | Fix |
| --- | --- |
| `ffmpeg` not found | Install FFmpeg and add it to `PATH`. |
| Source-map mismatch | Make `source_id` equal the original video basename and ensure every SRT is mapped exactly once. |
| Segment boundary blocked | Inspect the same-source SRT; low confidence or distant competing time points require correcting the source text/SRT. |
| No subtitle output for `前贴` | Expected behavior; pre-roll is treated as non-subtitled material. |
| Garbled Chinese in terminal | The files are UTF-8; use a UTF-8 terminal or inspect with Python using `-X utf8`. |
