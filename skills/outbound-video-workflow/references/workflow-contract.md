# 出单视频工作流契约

本契约中的 controller 命令必须使用根目录 `README.md` / `ONBOARDING.md` 从当前主机 `日志/environment-gpu/<computer>.json` 的 passed 回执取得的 `$ControllerPython` 与 `$RepoRoot`。禁止裸 `python`、PATH/global Python、Agent venv 或手猜 Controller；媒体执行复核 Controller、API URL 和必要运行时能力，环境变更时重新运行 `doctor_gpu.ps1`。

## Trigger

入口命令：

```text
/出单视频工作流
```

无项目路径时只提示准备材料，不执行处理。

带路径时开始执行：

```text
/出单视频工作流 项目路径：F:\path\project
```

## Input Contract

用户准备：

```text
用户提供的文件所在根目录（独立项目根目录）/
  输入/
    视频/
      same-name.mp4
    # srt/same-name.srt 与 纯文本/same-name.txt 由 SenseVoice 自动生成
```

视频、SRT 和 TXT 必须严格按 basename 一一配对。完整现有配对只校验复用；单边缺失阻断，不允许自动覆盖。与输入视频无关的 TXT/SRT 只写警告并忽略。

## Workspace Contract

总控自动创建：

```text
用户提供的文件所在根目录（独立项目根目录）/
  工作区/
    文案汇总.docx
    文案拆解报告.md
    文案拆解来源映射.json
    重组候选计划.json
    桥接容量表.md
    桥接选择.json
    重组文案成品.docx
    重组文案来源映射.json
    重组说明与标签记录.md
    桥接文案清单.md
    桥接文案清单.json
    视频切片素材映射.json
    本批素材索引.json
    素材索引.json
    累计素材库/
      累计素材注册表.json
      重构输入快照.json
      历史去重报告.json
    终稿语义复核.md
    最终混剪执行配方.json
    最终混剪校验报告.md
    .cache/
      纯文本_工作副本/
      纯视频/
      纯视频_去BGM/
      bgm-work/
  日志/
    workflow_state.json
    workflow_execution.jsonl
    workflow_report.md
    mix_log.txt
  素材/                  # 固定为用户提供的项目根目录/素材；项目根目录应独立于代码仓库
    前贴/
    开头钩子/
    产品信息/
    下单引导/
    桥接视频/
    BGM/
    成片/
```

## Pure Video SRT Rule

`/前贴截取` finds the first official narration subtitle block. It cuts:

- video `[0, start)` to `前贴/`
- video `[start, end]` to `纯视频/`
- original SRT blocks from `start` onward to `纯视频/`

The pure-video SRT must preserve subtitle text from the original SRT and reset timestamps so the first retained block starts relative to `00:00:00,000`.

## State File

`日志/workflow_state.json`:

```json
{
  "project_root": "",
  "current_stage": "not_started",
  "completed_stages": [],
  "waiting_for_user": false,
  "required_user_actions": [],
  "next_stage": "",
  "artifacts": {
    "clean_docx": "",
    "decompose_report": "",
    "candidate_plan": "",
    "bridge_capacity": "",
    "final_word": "",
    "material_index": "",
    "semantic_review": "",
    "mix_recipe": ""
  },
  "bgm_status": "required",
  "workflow_version": "3.2.1",
  "workflow_spec_sha256": "",
  "updated_at": ""
}
```

示例中的空字符串表示尚未生成，不代表可以跳过该阶段。`workflow_version` 必须与仓库根目录的 `workflow_spec.json` 当前值一致；同版本的 `workflow_spec_sha256` 漂移会记录迁移日志，版本变化仍需人工确认。状态文件由 controller 自动写入，agent 不得手工编辑。

## Execution Log

`日志/workflow_execution.jsonl` 是只追加的执行审计日志。每次总控动作与每个脚本阶段都必须写入 `started` 和终态 `passed`、`failed` 或 `blocked` 记录；记录包含工作流版本、规范哈希、阶段、动作、实际命令、产物路径、结果和错误摘要。

执行中断留下未闭合 `started` 时，后续入口会自动补写 `blocked` 后再续跑；`--recover-log` 仍可作为兼容的手动触发方式，且不推进业务状态。

## Agent Stage Receipt

Agent 阶段必须通过总控回执，不能直接编辑 `workflow_state.json`：

```powershell
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" --continue
```

回执会执行正式验收、记录产物路径，并且只推进一个状态。`failed` 或 `blocked` 回执必须附加 `--error-summary`，且不推进状态。

候选阶段的 `工作区/桥接容量表.md` 由 controller 根据正式候选计划生成并验收；agent 只提交候选计划和说明，不得伪造桥接容量表。候选计划必须含 `coverage_audit`：全部 K→P 与 P→CTA 配对评分和理由、全部合格路径的候选，或逐条记录的安全桥接事实边界。任何缺失路径都会阻断回执。终稿复核回执必须使用用户保存的 Word，并在报告中记录其 SHA-256；Word 后续发生变化时必须重新复核。

## Stage Acceptance

| Stage | Acceptance |
|---|---|
| preflight | input folders exist; video/SRT pairs counted; workspace exists |
| copy-cleaning | `工作区/文案汇总.docx` exists |
| preroll-extract | `素材/前贴/` exists; `.cache/纯视频/` has paired video/SRT files |
| remove-bgm | `.cache/纯视频_去BGM/` has paired video/SRT files; failures stop the workflow |
| copy-decompose | 三类文本目录与 `文案拆解来源映射.json` 中声明的实际角色一致；缺失角色只记录，不生成占位文本；报告存在 |
| video-split | 每段文本只在来源映射绑定的同源 SRT 内按 Hook→产品→CTA 匹配；本批已有角色均有视频/SRT/TXT 配对并发布到累计素材注册表；`素材索引.json` 是当前全部有效素材快照 |
| candidate-recompose | `重组候选计划.json` has semantic scores, global stable source IDs, one product, and a complete recomputable `coverage_audit`; every K→P has one evidence-backed relationship, and missing qualified routes block the stage |
| candidate-finalize | 历史正式方案和未删除成片已按 K/P/CTA 核心重叠率过滤，并生成容量表和去重报告 |
| bridge-selection (controller) | controller 读取已过滤候选结果生成 `桥接容量表.md`; selected count creates Word, source map and bridge list |
| manual-gate | state has `waiting_for_user: true`; saved Word, bridge videos and `BGM/` requested; controller then runs `--prepare-final-review` to reuse valid SRT or safely generate missing ones |
| final-semantic-review | `终稿语义复核.md` rechecks the user-saved Word, records its SHA-256 and every source copy ID |
| video-mix (controller only) | controller `--mix` validates final Word/review/index/bridge/BGM, then final videos with BGM exist; mix log updated |

## Final Recipe Matching Rule

Final mixing resolves each user-saved Word paragraph against the material index or bridge SRT:

1. Use normalized exact matching first.
2. If an SRT typo prevents an exact match, allow fuzzy matching only inside the expected role pool.
3. Short text requires a score of at least `0.82`; other text requires `0.90`.
4. The best candidate must exceed the second candidate by at least `0.08`.
5. Record the result as `match_mode` in `最终混剪执行配方.json`; lower-confidence or ambiguous results stop the workflow.

## Multi-hook Final Recipe

`最终混剪执行配方.json` preserves the Word paragraph order exactly. Each copy's
`segments` list may contain `hook{1..3}` followed by optional `bridge{0..1}`,
then `product` and `cta`. The bridge, if present, must appear immediately after
the last hook. Hook `material_id` values must be unique within the copy.
`pre_roll_mode=matched` means only the first hook selects the pre-roll asset;
`pre_roll_mode=none` means `pre_roll_video` is empty and the final timeline
starts directly with the first hook segment.

The existing strict `<60%` core-duration formula remains the only repetition
calculation. Core identity is position-aware within each role
(`hook:01:<id>`, `hook:02:<id>`, `product:01:<id>`, `cta:01:<id>`), so reordered
hooks share duration only where the same material remains at the same role
position. Bridge, pre-roll and BGM remain excluded from the denominator.

## User-Facing Pause Text

```text
已按您选择的桥接数量生成初稿，并完成视频拆碎。

请处理：
1. 可编辑并保存 `重组文案成品.docx`；其保存结果将作为混剪依据。
2. 根据桥接文案清单制作桥接视频并放入。桥接目录允许新旧素材混放：已有合法同名 SRT 的旧历史桥接视频直接复用；没有 SRT 的新增桥接视频由 `--prepare-final-review` 直接通过 SenseVoice 生成同名 SRT，不要求文件名包含 Bridge ID；任何已有 SRT 都不会覆盖：
   素材/桥接视频/
3. 准备混剪 BGM 音频，并放入：
   素材/BGM/

完成后回复：
已处理完成，可以混剪
```

## Final Mix BGM Rule

`/视频混剪` must randomly select one BGM file from `素材/BGM/` for each final video. BGM starts after the pre-roll timeline, uses a uniform `-12dB` volume, fades in briefly, and fades out near the ending. Final output contains video only; no final SRT is generated.
