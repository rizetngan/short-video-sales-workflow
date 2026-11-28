---
name: video-mix
description: Use when the user invokes /视频混剪, asks to combine pre-roll, hook, bridge-copy, product-info, CTA videos into final short videos, or needs final videos generated from 重组文案成品.docx with random BGM mixed after the pre-roll timeline.
---

# Video Mix

## Overview

Use this skill to generate final short videos from `重组文案成品.docx`. The Word file is the recipe; material folders are the source library. Final output is the mixed video with BGM and, when a newly added bridge was generated an SRT by the controller, a selectable MP4 subtitle track containing that bridge's shifted cues.

## Required Inputs

```text
工作区/重组文案成品.docx
素材/前贴/
素材/开头钩子/
素材/桥接视频/
素材/产品信息/
素材/下单引导/
素材/BGM/
日志/mix_log.txt
```

Use `桥接视频/` as the standard bridge material folder.

## BGM Rule

For every final video:

1. Randomly select one audio file from `BGM/`.
2. Do not place BGM over the pre-roll segment.
3. Start BGM after the pre-roll duration.
4. Set every BGM volume to `-12dB` relative to its original level so it sits below the spoken audio.
5. Add short fade-in at the BGM start.
6. Add fade-out at the end of the final video.
7. Preserve original spoken audio; BGM must not cover or replace narration.

Use:

```powershell
python scripts\mix_bgm_after_preroll.py --input-video "成片_无BGM.mp4" --bgm-dir "素材\BGM" --output-video "成片.mp4" --preroll-duration 3.2
```

The video mixing script should call this after concatenating materials and before final handoff.

## Matching Rule

- Blue text in `重组文案成品.docx` maps to `桥接视频/`.
- Non-blue source text maps to `开头钩子/`, `产品信息/`, or `下单引导/` by SRT text similarity.
- `前贴/` is selected before hook; prefer the pre-roll matching the selected hook source when available.

## Blocking Conditions

Stop before mixing if:

- `BGM/` is missing or empty.
- `桥接视频/` has video files without matching SRT files. Controller must first run `--prepare-final-review`, which reuses valid same-name SRT files and generates SRT only for videos that lack one; only a failed completion report may block final semantic review/mixing.
- `重组文案成品.docx` is missing.
- Any required material folder is missing.
- A final recipe cannot match required material.

## Bridge subtitle track

The final manifest carries the controller's `asset_class` for each bridge. During
manifest mixing, only `new_generated` bridge SRT cues are shifted by the actual
pre-roll and preceding segment durations and muxed as a selectable `mov_text`
track after BGM mixing. Historical bridge assets remain reusable without being
silently reclassified; their subtitle tracks are not added by this new step.

## Multi-hook manifest rule

The final manifest may contain `hook{1..3}` followed by optional `bridge{0..1}`,
then `product` and `cta`. The bridge, when present, must appear immediately
after the last hook. Hook `material_id` values must all be distinct. When
`pre_roll_mode=matched`, only the first hook selects the pre-roll asset; when
`pre_roll_mode=none`, no pre-roll is added to the final timeline.

## Output

```text
素材/成片/
  文案_01.mp4
日志/mix_log.txt
```

Record the selected BGM file for each final video in the mix report or log.
