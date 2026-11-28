# 出单视频工作流恢复手册

本手册用于处理可恢复的中断、失败和阻断。默认策略是 fail-closed：证据不足就停在当前阶段，不重跑前置阶段，不覆盖用户产物。

本手册处理媒体任务恢复，不是环境部署入口。若根因是新电脑接入、venv/依赖、SenseVoice 服务或 doctor 验收，第一份文件必须返回根目录 `项目接入指令.txt`，按当前主机 formal report 的 profile/URL/mode/cache 恢复；不得从本手册直接拼装 bootstrap 命令。

共享工作区与本地副本的环境恢复也不得混用：同机多 Agent 或多机共享盘先等待同一仓库写锁；异地本地副本只使用自己的 venv、缓存、计划和 per-host report，不能从另一副本复制恢复材料。

恢复命令须使用当前主机 passed report 中的 `$ControllerPython`，不得使用裸 `python`、PATH/global Python、Agent venv 或手猜 `.venv-controller*`。`--recover-log` 和失败回执属于元数据动作，只校验状态和日志，不重跑环境 doctor；实际媒体处理仍会复核当前报告、Controller、API URL 与所需运行时能力。

## 快速决策树

```text
启动/续跑
  ├─ workflow_spec 版本变化？ -> BLOCKED，先确认迁移，不执行业务
  ├─ 同版本 workflow_spec 哈希变化？ -> 自动记录迁移后继续
  ├─ 有未闭合 started 日志？ -> 自动标记 blocked，再从当前阶段重试
  ├─ 当前状态与允许动作不匹配？ -> BLOCKED，不使用跳关参数
  ├─ 关键输入/输出哈希漂移？ -> BLOCKED，查明改动；用户产物需重新复核
  ├─ agent 回执 failed/blocked？ -> 修复当前阶段后只重提该阶段
  ├─ BGM/桥接素材不完整？ -> 等用户补齐，不能进入 mix
  └─ 所有校验通过？ -> 由 controller 执行下一阶段或 --mix
```

## 常见故障处理

### 0. SenseVoice 转写失败

读取当前主机 passed per-host report，沿用其中的 `sensevoice.profile/api_url/requested_mode` 以及 strict doctor 记录的 ModelScope/BGM cache。媒体入口只做服务可达性检查；环境本身需要修复时，才按 `项目接入指令.txt` 创建新 AttemptId、重新生成 context、部署并写新报告。local API 不可达时只能用项目启动器；remote API 不可达时不得启动本机替代服务。端口契约冲突时不得停止未知进程。若某视频只有 TXT 或只有 SRT，保留现场和 `日志/transcription_report.json`，由人工决定补回配对或移走残件；总控不会覆盖。最后只从 `transcription` 状态续跑。

### 1. 未闭合执行日志

症状：`日志/workflow_execution.jsonl` 中有 `result=started`，但没有相同 `event_id` 的 `passed`、`failed` 或 `blocked`。

处理：

```powershell
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" --recover-log
```

该命令只补写 `blocked` 审计记录，不推进业务状态。检查进程是否仍在运行、输出是否完整；确认后从当前允许阶段重新执行。不得删除或覆盖 JSONL 历史记录。

### 2. 规范版本或哈希变化

症状：状态中的 `workflow_version` 或 `workflow_spec_sha256` 与当前 `workflow_spec.json` 不一致。

处理：停止续跑，保留原状态和日志，记录变更原因。由项目维护者确认迁移方案；没有明确迁移记录时，不得用旧状态强行 `--resume-candidate` 或 `--mix`。

### 3. 终稿 Word 或阶段输入变化

症状：用户保存的 Word 与终稿语义复核记录不一致，或阶段输入已不满足其结构验收。

处理：

- 自动生成文件：由所属阶段重新验证；不满足结构验收时从当前阶段重新生成并重新回执。
- 用户 Word：把当前内容视为新输入，重新做终稿语义复核；不得恢复旧 Word 覆盖用户修改。
- 无法判定来源：标记 `blocked`，交由用户确认。

### 4. Agent 回执失败或阻断

失败/阻断回执必须包含 `--error-summary`。先修复当前阶段的输入或环境，再重复同一个 `--record-agent-stage` 回执；不要推进到下一阶段，也不要重跑已通过的媒体阶段。

```powershell
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" `
  --record-agent-stage copy-decompose --stage-result blocked `
  --error-summary "缺少工作区/文案汇总.docx"
```

### 5. BGM 环境或素材失败

`audio-separator`、模型、CUDA、ffmpeg 失败时，先记录命令和错误摘要。环境接入中的 `Gpu`→`Cpu` 或 `Both`→单模式切换属于 BGM mode 变更，必须以新 AttemptId 重新生成计划包并完成 strict doctor/正式报告，不能在原尝试中静默降级；媒体阶段只能使用当前 passed report 已选 runtime。若仍失败，停在 `remove-bgm`，不能把含 BGM 的纯视频送入后续阶段。`素材/BGM/` 为空或格式不可读时，停在人工闸口等待用户补齐。

### 6. 混剪失败

确认最终 Word、终稿复核报告、素材索引、桥接视频/SRT 和 BGM 均通过所属阶段验收后，再由 controller 重新执行 `--mix`。不要让 agent 直接调用 `/视频混剪`，不要使用初稿或缓存 JSON 替代用户保存 Word。

## 禁止的恢复动作

- 删除 `workflow_execution.jsonl` 以“清理”错误；
- 手工编辑 `workflow_state.json` 伪造完成状态；
- 用 `--mix`、`--bridge-count`、`--resume-candidate` 跳过前置阶段，或伪造转写报告；
- 用旧初稿覆盖用户保存的 `重组文案成品.docx`；
- 哈希不一致时只修改报告、不重新验收；
- 因单个 agent 不可控而改写 `workflow_spec.json` 或绕过正式 Skill。

## 恢复后的验证

恢复完成后，至少执行以下只读检查并把结果留在执行日志或报告中：

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
& $ControllerPython -B -m json.tool "<项目根目录>\日志\workflow_state.json" > $null
Get-Content -LiteralPath "<项目根目录>\日志\workflow_execution.jsonl" -Encoding UTF8 | ForEach-Object { $_ | ConvertFrom-Json | Out-Null }
& $ControllerPython -B "$RepoRoot\scripts\run_workflow.py" --project "<项目根目录>" --help
```

只有日志已闭合、规范版本兼容、当前阶段允许、所需阶段验收通过，才可继续执行。
