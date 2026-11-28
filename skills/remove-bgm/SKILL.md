---
name: remove-bgm
description: Use when the user invokes /去除BGM, asks to remove background music from pure short-video materials, or needs video audio separated so vocals are kept and matching SRT files remain usable.
---

# Remove BGM

## Overview

Use this skill to remove BGM from pure video materials after `/前贴截取`. It keeps the separated vocal track, muxes it back into the video, and copies the matching SRT.

## Command

Run from the workflow project root:

```powershell
.\.venv-bgm-gpu\Scripts\python.exe .\scripts\remove_bgm.py --input "<纯视频目录>" --output "<纯视频_去BGM目录>" --work "工作区\.cache\bgm-work"
```

Default input/output in `/出单视频工作流`:

```text
工作区/.cache/纯视频/
工作区/.cache/纯视频_去BGM/
```

## Requirements

- `ffmpeg` must be on PATH.
- `.venv-bgm-gpu` should contain `audio-separator[gpu]`.
- `.venv-bgm-gpu` should contain `onnxruntime-gpu` and CUDA/cuDNN runtime DLLs.
- Source videos should have matching `.srt` files in the same folder.

## Output

For each source:

```text
原文件_去BGM.mp4
原文件_去BGM.srt
remove_bgm_report.json
```

The SRT is copied from the pure-video SRT. It is not regenerated.

The controller passes the pinned model `model_bs_roformer_ep_317_sdr_12.9755.ckpt` from `workflow_spec.json`. Warm this model into the local audio-separator cache before a long batch. Direct callers must pass `--model "<model filename>"` explicitly; do not rely on a moving package default.

## Controller Rule

`/出单视频工作流` must run this immediately after `/前贴截取` and before `/文案拆解`.

If any item fails, stop and report the failed files. Do not continue to `/视频拆碎` with unprocessed pure videos.

## Known Boundary

The default `audio-separator` model can fail on extremely short audio, observed with a 1-second synthetic clip. Treat failures as blocking and report the file for manual handling or model adjustment.
