# 出单视频工作流：Agent 接入指南

本文件面向第一次接入本项目的 agent 或宿主。目标是让 agent 在不猜测流程、不越权写文件的前提下完成自检、领取单阶段任务并提交可审计回执。

## 先读什么

媒体工作流首次接入需读取 `docs/UPGRADE_V3_2.md`，确认旧状态迁移与候选文案的语义覆盖门禁。GPU 环境接入只以根目录 `项目接入指令.txt` 为准。

入口按任务画像互斥：环境部署、新电脑接入、安装依赖、修复 venv、服务接入或 doctor 验收，第一份文件必须是根目录 `项目接入指令.txt`；媒体处理、续跑或阶段任务才从本文件开始。不得先按本文件拼装环境方案再补读接入指令。

按以下顺序完整阅读，`workflow_spec.json` 是机器可读的流程真相，其他文档不得与它冲突：

0. `ONBOARDING.md`（当前文件，媒体任务的第一份文件）。
1. `AGENTS.md`：项目级安全、编码、路径和状态机规则。
2. `workflow_spec.json`：阶段、允许转移、owner、输入、输出和验收器。
3. `skills/outbound-video-workflow/SKILL.md`：总控职责、闸口和续跑语义。
4. `skills/outbound-video-workflow/references/workflow-contract.md`：输入输出契约、哈希和日志要求。
5. `skills/outbound-video-workflow/references/stage-task-cards.md`：当前阶段的任务卡与回执命令。
6. 对应专项 Skill 的 `SKILL.md`，例如 `skills/copy-tag-decomposer/SKILL.md`、`skills/copy-tag-recomposer/SKILL.md`。
7. 首次接入 v3.3.0 时读 `docs/UPGRADE_V3_2.md` 与 `docs/UPGRADE_V3_3.md`；需要恢复历史任务时读 `RECOVERY_RUNBOOK.md`。

找不到对应 Skill、阶段不明确或输入不完整时，必须返回 `BLOCKED`，不能用自定义脚本替代正式 Skill。规范变化不再作为持久化运行锁；旧状态只做一次性迁移。

## 专项 Skill 路径

以下路径相对于仓库根目录，名称与调用命令一一对应：

| 调用命令 | 正式 Skill |
|---|---|
| `/出单视频工作流` | `skills/outbound-video-workflow/SKILL.md` |
| `/文案清洗` | `skills/clean-and-merge-copywriting/SKILL.md` |
| `/前贴截取` | `skills/extract-video-pre-roll/SKILL.md` |
| `/去除BGM` | `skills/remove-bgm/SKILL.md` |
| `/文案拆解` | `skills/copy-tag-decomposer/SKILL.md` |
| `/文案重构` | `skills/copy-tag-recomposer/SKILL.md` |
| `/视频拆碎` | `skills/video-splitter/SKILL.md` |
| `/视频混剪` | `skills/video-mix/SKILL.md` |

宿主应把仓库根目录作为 Skill 搜索根；如果宿主不支持本地 Skill 发现，必须由 controller 显式加载上述文件，不能根据命令名称猜测替代实现。

## 项目路径与素材目录

用户传入的是视频项目工作区根目录（由当前电脑实际挂载位置决定）。所有项目产物都在该目录下：

```text
用户提供的文件所在根目录（独立项目根目录）/
  输入/视频/       # 总控自动创建；根目录视频会安全归档到这里
  输入/srt/        # SenseVoice 自动生成
  输入/纯文本/     # SenseVoice 自动生成
  工作区/          # 中间产物与最终配方
  日志/            # 状态、执行日志、报告
  素材/            # 统一素材根目录（必须保留此路径）
    前贴/
    开头钩子/
    产品信息/
    下单引导/
    桥接视频/
    BGM/
    成片/
```

用户可以直接把视频放在用户指定的独立项目根目录；入口会先验证独立项目路径。环境门禁通过后，总控会创建标准输入目录并在无同名冲突时归档视频。不要把素材改指向 `工作区/素材` 或仓库根目录的 `素材`。`workflow_spec.json` 的 `material_root` 为 `素材`，混剪前的桥接视频和 BGM 也必须放在用户项目根目录的 `素材/` 下。

## 角色与最小权限

| 角色 | 允许做什么 | 必须读 | 不得做什么 |
|---|---|---|---|
| controller | 预检、调用自动阶段、校验回执、推进状态、执行 `--mix` | `AGENTS.md`、`workflow_spec.json`、总控 Skill、契约 | 代替 agent 编造文案；绕过闸口；手工改状态 JSON |
| copy agent | 调用 `/文案拆解`，写三个正式文本目录和报告 | 文案拆解 Skill、对应任务卡 | 生成候选或 Word；进入视频阶段；改流程文件 |
| recompose agent | 基于视频拆碎后发布的累计素材快照调用 `/文案重构` 候选阶段，或终稿语义复核阶段 | 文案重构 Skill、对应任务卡、契约 | 候选阶段生成最终 Word；复核阶段覆盖用户 Word；直接混剪 |
| media/controller | 调用 `/视频拆碎`、发布累计素材快照、历史去重、桥接选择和自动校验 | 视频拆碎 Skill、契约、规范 | 改用户终稿；用不匹配素材凑数 |
| mix/controller | 仅由 controller 执行 `run_workflow.py --mix`，调用 `/视频混剪` | 视频混剪 Skill、契约、终稿复核报告 | agent 直接运行混剪或跳过复核 |

每个 agent 一次只接受一张任务卡。阶段完成、失败或阻断都必须通过总控回执；不得直接写 `日志/workflow_state.json`。

## 环境门禁（本文件只引用，不自行部署）

媒体阶段要求仓库内 Controller Python 3.11.x、本地 GPU SenseVoice API、GPU BGM runtime、FFmpeg/FFprobe/H.264/AAC。文件存在、端口打开或全局 Python 有包都不能替代 `doctor_gpu.ps1` 的实际验收。

环境准备、新电脑部署、服务启动和 doctor 验收统一按 `项目接入指令.txt` 执行。固定路径是本地 GPU SenseVoice、`.cache\modelscope` 与 `.cache\audio-separator-models`；媒体 agent 不得直接照抄零散 bootstrap 命令，也不得引入 CPU、远程 profile、计划包或旧报告链。

执行任何会写媒体状态或执行日志的入口前，必须从当前主机 `日志/environment-gpu/<computer>.json` 的 `controller_python` 读取 `$ControllerPython`，确认回执为 `passed` 且解释器位于仓库内并存在。禁止使用裸 `python`、PATH/global Python、Agent venv 或手猜 `.venv-controller*`。`run_workflow.py` 复核 Controller 与 API URL；环境变更时重新运行 `doctor_gpu.ps1`。

## 接入执行协议

1. controller 读取当前状态和规范哈希，并自动闭合未完成日志；`in_progress`、活动 PID 或活动 worker 存在时，当前 Agent turn 不得结束。
2. controller 下发一张任务卡，明确阶段、输入、输出、禁止行为和验收标准。
3. agent 只调用任务卡指定的 Skill，完成后检查输出。
4. agent 只生成当前阶段声明产物；继续运行 Controller 后由 Controller 直接验收并推进，不再提交外部阶段回执。
5. controller 验收回执、记录产物路径和阶段结果并推进一个状态；不通过则停止。处于 `waiting-for-bridge-and-final-word` 时，用户发出继续信号即执行 `--continue`；桥接视频/SRT 的历史复用与新增补字幕由 Controller 统一判断，Agent 不得按 Bridge ID 或文件数量提前阻断。
6. 人工闸口由用户完成，下一次只从 `日志/workflow_state.json` 续跑；工具输出超时只能进入观察，不得发送 final。

最小回执示例：

```powershell
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<视频项目工作区根目录>" `
  --record-agent-stage copy-decompose --stage-result passed
```

不要使用 `--mix`、`--bridge-count` 或 `--resume-candidate` 绕过当前状态。先运行 `--next-task` 获取当前阶段唯一的责任方、输入、人工事项和下一条命令；该命令只读，不写状态、不触发环境 gate 或媒体处理。`--mix` 始终由 controller 调用，其他 agent 只能提交终稿语义复核回执。

## 验收与交接

交接前必须确认：

- `日志/workflow_execution.jsonl` 每个执行事件有 `started` 与终态；
- `workflow_state.json` 的 `workflow_version` 与 `workflow_spec_sha256` 仍匹配；
- 关键产物由所属阶段完成结构和语义验收；
- 终稿复核记录用户保存 Word 的 SHA-256；
- `素材/桥接视频/` 中视频已准备，`素材/BGM/` 已准备；运行 `--prepare-final-review` 会复用合法 SRT，并为缺失 SRT 自动补齐后再进行成对校验。
- 若失败或阻断，日志中有错误摘要和下一步，而不是口头说明。

新宿主无法加载本地 Skill 时，不得自行重写 Skill；应报告宿主能力缺失，并由 controller 或用户补充正式 Skill 路径。
