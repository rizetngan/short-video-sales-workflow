# 阶段任务卡

总控每次只能向执行 agent 下发一张任务卡。agent 只完成当前卡片；缺输入、验收失败、规则冲突或不确定时，必须写 `BLOCKED` 回执，不能跳到下一阶段或修改流程文件。所有回执都追加写入 `日志/workflow_execution.jsonl`，不得直接编辑状态文件。以下命令中的 `$ControllerPython` 与 `$RepoRoot` 必须先按根目录 `README.md` / `ONBOARDING.md` 从当前主机 `日志/environment-gpu/<computer>.json` 的 passed 回执取得；禁止裸 `python`、global/Agent venv 或手猜 Controller。项目路径必须替换为实际项目根目录。

## 文案拆解

- 当前阶段：`copy-decompose`
- 允许调用：`/文案拆解`
- 输入：`工作区/文案汇总.docx`
- 输出：`素材/开头钩子/`、`素材/产品信息/`、`素材/下单引导/`、`工作区/文案拆解报告.md` 和 `工作区/文案拆解来源映射.json`；来源映射必须把每个 `copy_id` 绑定到原视频 basename 对应的唯一 `source_id`，缺失角色只记录，不生成占位文本。报告必须包含 `- [x] 人工复核拆分边界` 并列出发现的 ASR 错字/边界异常。
- 禁止：生成候选、生成 Word、改写总控文件、进入视频拆碎。
- 完成后继续运行 Controller；Controller 直接验收产物并推进。

## 候选重构

- 当前阶段：`candidate-recompose`
- 允许调用：`/文案重构` 的候选阶段
- 输入：Controller 在视频拆碎后发布的 `工作区/累计素材库/重构输入快照.json`
- 输出：含 `coverage_audit` 的 schema 2.1 `工作区/重组候选计划.json`、`工作区/重组说明与标签记录.md`；必须逐项覆盖 Hook 两两兼容、K→P、P→CTA 配对及全部合格路径。Controller 展开 1～3 个 Hook 的有序排列，Hook 之间只排除明显重复或冲突，只由最后一个 Hook 裁决 K→P。`工作区/桥接容量表.md` 由 controller 根据已通过覆盖门禁的候选结果生成并验收，不由 agent 私自生成或修改。
- Bridge 质量门禁：每个 K→P 只提交一个 `relationship=direct|bridge|unrelated` 结论。只有 `bridge` 关系生成一个最终 Bridge，并写明 `bridge_gap`、`bridge_target`、`bridge_fit_reason`；不得批量套用通用安全句，不同 bridge ID 不得复用同一标准化文本。
- 关联防伪门禁：每个 K→P 必须引用当前 Hook 与产品原文，并说明具体语义缺口和结论理由。`semantic_taxonomy`、`material_semantics` 只能作为可选的召回或审计信息，不得成为第二套分类裁决。多个素材对可以共享同一种真实理由；禁止用理由措辞唯一性代替事实判断。零桥接数量由 Controller 从逐对关系派生，不要求 Agent 重复提交 `zero_bridge_review`。
- 禁止：生成最终 Word、跳过桥接容量表、修改既有媒体产物。
- 完成后继续运行 Controller；Controller 直接验收产物并推进。

## 终稿语义复核

- 当前阶段：`final-semantic-review`
- 允许调用：`/文案重构` 的终稿复核阶段
- 输入：用户保存的 `重组文案成品.docx`、素材索引、已执行 `--prepare-final-review` 后成对的桥接视频/SRT
- 输出：`终稿语义复核.md`
- 必填前两行：`工作流版本：<workflow_spec.json 中的 workflow_version>` 和 `终稿 SHA-256：<用户保存 Word 的 SHA-256>`
- 禁止：覆盖用户 Word、修改来源映射、直接混剪。
- 完成后继续运行 Controller；Controller 直接验收产物并推进。

## 混剪（仅 controller）

- 当前阶段：`video-mix`
- 允许调用：controller 执行 `& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" --mix`，由总控按规范调用 `/视频混剪`。
- 输入：终稿、复核报告、精确素材索引、配对桥接素材和 BGM
- 输出：最终执行配方、校验报告、成片和混剪日志
- 禁止：agent 直接调用 `/视频混剪`、修复文案、改来源映射或跳过终稿复核。混剪没有 agent 阶段回执，只有 controller 的 `started` 与终态日志。

对上述三个 agent 阶段，失败或阻断时，将 `--stage-result` 改为 `failed` 或 `blocked`，并通过 `--error-summary "<原因>"` 写入工作日志。混剪失败由 controller 的 `--mix` 自动写入终态日志。任何情况下不得直接编辑状态文件。

## 回执约定

`passed` 只能在当前阶段全部输出通过正式验收后提交；`failed` 表示阶段执行过但验收失败；`blocked` 表示缺输入、环境、权限、人工确认或规则不确定。修复后只重复当前阶段的回执，不得借机推进或重跑无关阶段。
