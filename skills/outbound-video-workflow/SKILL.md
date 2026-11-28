---
name: outbound-video-workflow
description: Use when the user invokes /出单视频工作流, or needs the project-local controller for short-video sales materials through semantic copy recomposition, bridge handoff, and exact final mixing.
---

# 出单视频工作流

## Agent 执行约束

- 所有会写媒体状态/日志的命令先按根目录 `README.md` / `ONBOARDING.md` 从当前主机 `日志/environment-gpu/<computer>.json` 的 passed 回执取得仓库内 `$ControllerPython` 与 `$RepoRoot`；禁止裸 `python`、PATH/global Python、Agent venv 或手猜 Controller。总控复核 Controller 与运行时可达性；环境变更时先重新运行 `doctor_gpu.ps1`。
- `workflow_spec.json` 是总控的机器可读唯一流程规范；状态不允许时必须停止，不能自行跳关。内部阶段完成不是用户交互点：当前 Codex 任务必须继续领取下一任务，`继续`不是合法的业务输入。
- 每个专项阶段只处理自己的任务边界；同一 Codex 任务必须连续领取并执行内部阶段，直到总控返回真正的用户闸口、完成或阻断。
- 每次总控动作和脚本阶段必须追加写入 `日志/workflow_execution.jsonl`；日志缺失或失败/阻断时不得推进状态。
- Controller 对三个语义阶段启动 `codex exec` worker；worker 只写任务卡声明的产物，禁止直接编辑状态或提交回执。worker 退出后 Controller 验收产物并独占提交回执，再继续自动循环。
- **Turn 生命周期硬规则**：只要 Controller、媒体 worker 或语义 worker 仍活动，当前 Agent turn 必须保持打开并持续读取状态；不得发送 final、不得把 `in_progress` 当作完成。只有真实人工闸口、`done` 或不可恢复 `blocked` 才能结束 turn；工具输出超时不改变此规则。
- 用户终稿复核必须绑定保存后的 Word SHA-256；哈希变化后必须重新复核。
- 当前 Codex 会话的系统权限声明决定能否写入；但业务路径门禁独立生效：ProjectRoot 必须为用户明确指定的独立媒体文件夹。非法路径必须在入口阶段报错，不能先执行转写或创建项目产物。

## 入口

用户只输入 `/出单视频工作流` 时，不能开始处理。提示其准备：

```text
用户提供的文件所在根目录（独立项目根目录）/
  输入/
    视频/
    # srt/ 与 纯文本/ 由 SenseVoice 自动生成
```

用户回复 `/出单视频工作流 项目路径：<绝对路径>` 后，先验证其为独立项目目录，验证通过才可运行；非法路径立即提示修正：

```powershell
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" --until bgm
```

## 总控阶段

| 顺序 | 阶段 | 执行者 | 关键产物/停点 |
|---:|---|---|---|
| 1 | SenseVoice 转写与技术校验 | 总控 | 同名 TXT/SRT、转写报告 |
| 2 | 预检、文案清洗、前贴截取、去 BGM | 总控 | `文案汇总.docx`、前贴、纯视频_去BGM |
| 3 | 文案拆解 | `/文案拆解` | 三类 TXT + 拆解报告 |
| 4 | 视频拆碎、累计素材发布 | 总控 | 本批素材索引、累计素材快照 |
| 5 | 候选重构、历史去重与容量表 | `/文案重构` + 总控 | 含覆盖台账的候选计划、去重报告、`桥接容量表.md` |
| 6 | 用户选择桥接数量 | 用户 + 总控 | 授权记录、初稿 Word、桥接文案清单 |
| 7 | 用户编辑终稿、制作桥接视频、放入 BGM | 用户 + 总控 | 总控自动补齐缺失桥接 SRT 的报告 |
| 8 | 终稿语义复核、精确混剪 | `/文案重构` + `/视频混剪` | 终稿复核、执行配方、成片 |

Agent 阶段回执依次为：

```powershell
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" --continue
```

任何专项阶段开始前，controller 先运行 `--next-task`。它返回当前阶段唯一的 owner、产物和回执命令。若 `auto_continue=true`，Controller 立即启动受控 CLI worker、验收产物、写入回执并再次运行下一阶段；不得向用户交接、结束回复或等待“任务卡”自行启动。`status=in_progress` 必须保持当前 turn 打开并继续读取；仅当 `user_gate=true`、`status=blocked` 或流程完成时退出循环。

内部连续执行顺序固定为：`/文案拆解` → Controller 验收 → 视频拆碎并发布累计素材快照 → 候选 `/文案重构` → Controller 验收并生成容量表 → 桥接数量闸口 → 终稿准备 → 终稿 `/文案重构` → Controller 验收 → 混剪。Controller 通过 Codex CLI 启动模型 worker，但模型从不拥有状态写权限；不得把内部活动阶段当作用户暂停点。

## 关键规则

- 一个项目目录只处理一个产品；新批输入会加入同一产品的累计素材库，不做多产品分组或跨产品混用。
- 用户只需在所提供项目根目录下准备 `输入/视频/`。完整同名 TXT/SRT 配对只校验复用；单边缺失、空文本、非法 SRT 或多余 basename 都必须阻断，不得覆盖或猜测。
- 拆解结果必须同时提供 `文案拆解来源映射.json`，将每个 `copy_id` 精确绑定到原视频 basename 对应的 `source_id`。视频拆碎只在该来源的 SRT 内按 Hook→产品→CTA 顺序匹配：精确匹配优先，可合并连续字幕块；只有唯一高置信且边界相邻的同源模糊匹配才可接受。低分、近似并列或远距离候选必须阻断；禁止按时长比例兜底切片。缺失角色不生成占位素材。
- 拆解通过后总控先拆碎并发布累计素材快照；`/文案重构` 对快照内全部有效 K/P/CTA 输出含 `coverage_audit` 的语义图。每个 K→P 只有一个 `direct|bridge|unrelated` 结论并引用当前两段原文；标签只能辅助召回或审计。只有 `bridge` 关系生成一个最终 Bridge，零桥接及路径汇总由 Controller 派生。图还必须逐项覆盖 Hook 两两不重复/冲突与 P/CTA；Controller 再展开 1～3 个 Hook 的全部合格有序排列，只用最后一个 Hook 裁决 K→P。覆盖门禁未通过，**不能**先输出最终 Word，也不能进入历史去重或容量表。
- 容量表只保留未与历史正式方案、以及未删除成片发生核心 K/P/CTA `>=60%` 重叠的方向；重复素材按角色内时间线序位识别，因此 A+B 与 B+A 只把相同序位的核心素材计为共同部分。Bridge、前贴和 BGM 不能稀释重复率。
- 总控从候选计划生成带哈希的 `组合优化方案.json` 与桥接容量表。用户按实际桥接数量选择；每档只保留满足语义匹配和核心素材重叠率 `<60%` 的可行组合，并用确定性选择与有限局部改进尽可能增加有效成片数，不要求额外的数学最优证明。
- 用户保存的 `重组文案成品.docx` 是最终混剪的唯一文案依据。来源映射只能帮助精确校验，不得覆盖用户修改。
- 当状态为 `waiting-for-bridge-and-final-word` 且用户回复“继续混剪”“已处理完成，可以混剪”等继续信号时，controller 直接执行 `--continue`；Agent 不得先按 Bridge ID、桥接视频数量或语义归属自行判断是否阻断。
- 用户确认桥接视频和 BGM 已准备后，controller 先运行 `--prepare-final-review`：有合法同名 SRT 的视频按历史素材原样复用；只有缺失 SRT 的视频调用 SenseVoice 生成并安装同名 SRT，生成不依赖 Bridge ID 或视频数量。全部桥接视频/SRT 成对后，再按保存后的 Word 文本匹配素材并调用 `/文案重构` 做一次语义复核，最后调用 `/视频混剪`。
- BGM 去除发生在前贴截取之后，自动处理纯视频；最终成片的 BGM 由用户放在 `素材/BGM/`。

## 人工回复

容量表生成后：

```text
需要制作 6 条桥接文案
```

用户保存终稿、桥接视频放入 `素材/桥接视频/`、BGM 放入 `素材/BGM/` 后，先由 controller 执行 `--prepare-final-review`；它不会覆盖已有合法 SRT：

```text
已处理完成，可以混剪
```

续跑时读取 `日志/workflow_state.json`、`workflow_execution.jsonl` 和现有产物，并校验所属阶段验收；不得重跑前贴截取、去 BGM 或视频拆碎，除非用户要求全量重启。日志存在未闭合事件时，若 worker 仍在运行则返回 `in_progress`；只有 worker 已退出才自动闭合为 `blocked` 并幂等续跑。
