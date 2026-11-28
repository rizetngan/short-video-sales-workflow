---
name: video-recombiner
description: Use when the user invokes /视频混剪 or asks to make final sales videos from a user-saved recomposition DOCX, paired bridge assets, and BGM.
---

# 视频混剪

## 输入

- 用户保存后的 `工作区/重组文案成品.docx`
- `工作区/重组文案来源映射.json`
- `工作区/素材索引.json`
- `素材/前贴/`、`开头钩子/`、`产品信息/`、`下单引导/`
- `素材/桥接视频/` 中视频/SRT 同名成对素材
- `素材/BGM/` 中至少一条音频
- `/文案重构` 生成的 `终稿语义复核.md`

## 强制流程

1. 运行 `build_final_manifest.py`，从用户保存的 Word 得到可追溯的 `最终混剪执行配方.json` 和校验报告。
2. 先做规范化精确匹配；因 SRT 错别字而未命中时，只允许在同角色素材池中进行受控模糊匹配：短文本分数至少 `0.82`、其他文本至少 `0.90`，且第一名必须比第二名至少高 `0.08`。任何低置信、歧义或角色顺序错误都阻断。
3. 只接受 `前贴 + hook{1..3} + product + CTA` 或 `前贴 + hook{1..3} + bridge{0..1} + product + CTA`；`bridge` 只能跟在最后一个 `hook` 后，`hook` 段的 `material_id` 必须互不重复。
4. 使用 `mix_from_manifest.py` 按配方中的视频路径与 SRT 混剪。禁止旧版跨文件夹宽松匹配、随机回退或任意猜测；受控模糊命中必须已在执行配方中记录分数。
5. 每个成片与历史成片的核心 K/P/CTA 实际时长重复度必须 `<60%`；共同素材按角色内时间线序位识别，Hook 换序后只有仍位于相同序位的核心素材计入共同部分。Bridge、前贴和 BGM 不得稀释重复率。
6. 合并视频和 SRT；前贴不写入新 SRT 时间线，后续字幕按实际视频时长偏移。
7. 从 `BGM/` 随机选一条音频，从前贴结束处开始混入，统一音量 `-12dB`，短淡入和结尾淡出；保留原视频口播声。

## 运行

先按根目录 `README.md` / `ONBOARDING.md` 从当前主机 passed schema 2.1 report 取得仓库内 `$ControllerPython` 与 `$RepoRoot`；媒体入口会在写入前复核报告链、AttemptId 和 fresh strict doctor。禁止裸 `python`、PATH/global Python、Agent venv 或手猜 Controller。

```powershell
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" --mix
```

成功产物：`素材/成片/*.mp4`、`日志/mix_log.txt`、`工作区/最终混剪执行配方.json`。
