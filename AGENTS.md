# 出单视频工作流项目规则

## 项目定位

本项目用于搭建 `/出单视频工作流` 总控系统。总控只负责调度、状态、目录、暂停和续跑；具体处理交给专项 skills。

## 入口规则

- 用户只输入 `/出单视频工作流` 时，不执行处理，只提示用户准备输入目录并回复项目路径。
- 用户提供项目路径后，才开始预检与自动执行。
- 用户回复 `已处理完成，可以混剪` 时，从 `日志/workflow_state.json` 续跑，不重跑前置阶段。
- `workflow_spec.json` 是机器可读流程真相；agent 每次只执行一个阶段，Controller 直接验收产物并推进。
- 每次总控与 agent 阶段都必须写 `日志/workflow_execution.jsonl`；未闭合日志、规范版本变化或关键产物哈希变化时必须阻断。
- 入口按任务画像互斥：环境部署、新电脑接入、安装依赖、修复 venv、服务接入或 doctor 验收，第一份文件必须是根目录 `项目接入指令.txt`；媒体工作流/阶段执行第一份文件是 `ONBOARDING.md`。不得先按后者拼装环境方案再补读前者。
- 环境任务必须按 `项目接入指令.txt` 的 GPU-only 单路径执行：统一运行 `scripts/setup_gpu.ps1` 与 `scripts/doctor_gpu.ps1`，并以当前主机 `日志/environment-gpu/<computer>.json` 的 `passed` 回执为唯一接入依据。不得再要求 profile、计划哈希、AttemptId、历史报告链或 CPU/远程分支。

## 会话权限与项目根目录

- 当前 Codex 会话的系统权限声明是最高权限依据。会话明确为 `danger-full-access`、`unrestricted` 或等价最高级别时，不得再依据 `workspace_roots`、仓库位置或历史 `workspace-write` 配置推断用户项目不可写。
- 只有系统上下文明确声明 `managed`、`workspace-write` 或具体只读/可写边界时，才报告文件系统权限限制；报告必须列出实际允许写入路径与被阻断的目标路径。
- RepoRoot 是代码仓库；ProjectRoot 是用户明确指定的独立媒体文件夹。不得将仓库根、上级目录或保留代码/运行时目录作为项目。

## 标准输入

```text
用户提供的文件所在根目录（独立项目根目录）/
  输入/
    视频/
    # srt/ 与 纯文本/ 由 SenseVoice 自动生成
```

## 标准输出

```text
用户提供的文件所在根目录（独立项目根目录）/
  工作区/
  日志/
  素材/
```

详细契约见 `skills/outbound-video-workflow/references/workflow-contract.md`。

## Skill 边界

| Skill | 职责 |
|---|---|
| `/出单视频工作流` | 总控、预检、状态、暂停、续跑 |
| SenseVoice `/transcribe` | 控制器自动转写并生成同名 TXT/SRT、技术校验报告；不得伪造产物 |
| `/文案清洗` | 纯文本清洗并合并为 Word |
| `/前贴截取` | 输出前贴、纯视频、从原 SRT 截取并归零的纯视频 SRT |
| `/文案拆解` | 拆为开头钩子、产品信息、下单引导 |
| `/文案重构` | 先生成单产品语义候选计划和桥接容量依据；用户选择后生成初稿，并复核用户保存终稿 |
| `/视频拆碎` | 使用纯视频和纯视频 SRT 切三类视频素材，并写入精确素材索引 |
| `/视频混剪` | 使用已校验的终稿精确执行配方生成成片，并在前贴后随机混入 BGM |

## 人工闸口

转写阶段在人工闸口之前自动执行：完整 TXT/SRT 配对只校验复用；单边缺失、空文本、非法 SRT 或多余 basename 必须阻断，禁止覆盖人工修订。

自动流程先在桥接容量表后暂停，等待用户选择桥接数量；选择后生成可编辑初稿并在素材闸口暂停。BGM 必须在 `/前贴截取` 后自动从纯视频中去除；最终混剪 BGM 由用户放入 `素材/BGM/`。只有用户保存终稿、确认 `桥接视频/` 视频/SRT 成对且 `BGM/` 已准备好，并完成 `终稿语义复核.md` 后，才能进入 `/视频混剪`。

`/文案拆解` 与 `/文案重构` 必须按对应 skill 规则正式执行，禁止用 non-skill、simple、heuristic 脚本替代或伪造产物。用户保存的 `重组文案成品.docx` 是最终混剪依据；禁止用初稿或缓存 JSON 覆盖用户修改。字幕错别字只允许同角色内唯一高置信的受控模糊匹配，必须记录分数，禁止宽松跨文件夹猜测。

- **人工闸口物理防越防伪约束**：当工作流状态为 `waiting-for-bridge-and-final-word` 时，Agent 必须坚决保持非侵入状态，**绝对禁止**使用编程脚本、FFmpeg 命令或其它拷贝等方式在 `素材/桥接视频/` 或 `素材/BGM/` 目录下伪造、模拟或写入任何占位视频、音频或字幕文件。Agent 在此阶段仅允许进行只读性质的路径及文案内容审计，输出桥接文案清单与修改路径，完成后**必须立即结束 turn 停止运行**，静候用户在物理世界完成真实视频录制、音轨放置并发出续跑信号。

- **自动阶段 turn 生命周期**：只要 Controller、媒体 worker 或语义 worker 仍活动，当前 Agent turn 必须保持打开并持续读取状态；不得发送 final，不得把 `in_progress` 当成完成。只有人工闸口、`done` 或不可恢复 `blocked` 才能结束 turn；工具输出超时不改变此规则。

## 修改规则

- 先读后写，中文路径按 UTF-8 安全流程处理。
- 不修改既有产物文件，除非任务明确要求。
- 项目级文档可以放在根目录；skill 内只放 `SKILL.md`、`agents/` 和必要 references。
- 每次修改后更新 `TODO.md` 和 `CHANGELOG.md`。
- **解释器隔离**：不得使用任何 Agent/桌面应用附带的解释器执行本项目测试或工作流，尤其禁止 `AppData\\Local\\hermes\\hermes-agent\\venv\\Scripts\\python.exe`。完整测试与媒体工作流只使用当前主机 `日志/environment-gpu/<computer>.json` 指定的 Controller Python；缺依赖的静态检查只使用仓库 `portable\\python311\\python.exe`。不满足时报告环境阻断，不得借用外部 Agent venv。

## PowerShell 防踩坑规则

- 涉及删除、移动、覆盖、批量路径处理、进程停止、环境安装等有副作用操作时，禁止临场使用不熟悉的 PowerShell 简写或复杂数组语法。
- 先用只读命令打印目标清单，确认目标数量和绝对路径；再用固定模板逐项处理。
- 多路径操作优先使用显式数组变量和 `foreach`，每个路径都用 `Resolve-Path -LiteralPath` 校验，并确认结果位于预期工作区内。
- 删除目录前必须使用 `Test-Path`、`Resolve-Path` 和工作区前缀校验；通过后使用 `Remove-Item -LiteralPath <resolved-path> -Recurse -Force`，不拼接字符串命令。
- 如果 PowerShell 语法不确定，先运行无副作用的最小验证，例如打印数组元素、`Test-Path`、`Get-Item`、`Get-Process`，确认写法正确后再执行有副作用命令。
- 对后台进程操作时，先用 `Get-CimInstance Win32_Process` 输出 `ProcessId/Name/CommandLine`，再按确认过的 `ProcessId` 逐个处理，避免误杀无关进程。

## Release checks

At the start of a new work session, run `python scripts/release_update.py --check` once if Python is available. If Python is absent, read the official public latest release page instead. An unavailable check never blocks normal work. Show the installed and latest versions when an update exists; ask the user before applying. Only after explicit approval, and when no workflow is running, run `python scripts/release_update.py --apply vX.Y.Z` using the exact approved tag. Never run reset, force checkout, stash, or overwrite project/user files to make an update succeed. If blocked, continue on the current version or review the release in a separate checkout. Restart the agent session after updating.
