# v3.2.1 项目升级方案

## 目标

把输入收敛为“只提供视频”，由总控调用 SenseVoice `/transcribe` 生成同名 TXT/SRT，再接入清洗、前贴、去 BGM、文案拆解、语义重构、视频拆碎和混剪。同时修复弱环境验收、模板化语义结论、桥接数量误授权和中间阶段不可续跑问题。

## 问题、原因与措施

| 已发现问题 | 根因 | v3.2/v3.2.1 措施 | 阻断条件 |
|---|---|---|---|
| 用户必须自行准备视频、TXT、SRT | 没有正式 ASR 阶段 | 新增 `transcription` 状态与 SenseVoice 适配器 | API 不可用、client 缺失、配对不完整 |
| 复制 venv 到别的电脑不能启动 | venv 绑定创建机绝对解释器 | 目标机创建环境；坏目录保留并使用版本化/recovery 目录 | 复用旧 venv 不算完成 |
| 环境接入会假通过 | 只看文件、端口或 endpoint 名；Agent/global Python 可冒充项目环境；plan 被当成结果 | v3.2.1 统一入口，helper/writer 代码级拒绝 venv、AttemptId 绑定、schema 2.1 per-host 报告链、fresh strict doctor | 任一契约/哈希/主机证据不匹配 |
| 版本锁仍可能下载错误 artifact | 只有版本 pin，没有 wheel 内容哈希；pip 可从不同来源解析 | 完整 transitive lock 补目标平台 artifact SHA-256，安装强制 `--require-hashes`，仅批准 PyPI/官方 PyTorch index；只有 sdist 时等待受控 wheel-build 授权 | 缺 hash、lock 漂移、source-only 未获构建授权、未知镜像或环境版本不精确 |
| 多盘空间被单盘数字掩盖 | 只检查仓库盘，忽略 SenseVoice/cache 在其他盘 | schema 2.1 逐盘预算/前后空间/5 GiB 余量，bootstrap/doctor/writer 三方核对 | 任一涉及盘不足、cache drive 错误或落盘前余量下降 |
| GPU 安装却实际走 CPU | 目录名代替真实能力判断 | GPU 同时要求 CUDAExecutionProvider 与 torch CUDA | requested/actual mode 不一致 |
| 中间 `--until` 后重复执行 | 清洗/前贴/去 BGM 未写正式状态 | v3.2.1 增加三个自动阶段状态转移 | 当前状态不允许动作 |
| 转写错字和字幕边界进入后续 | 结构检查不能判断 ASR 语义 | 检查非空/同名/SRT 时间轴；拆解报告强制人工复核 | 报告未勾选、空片段、时间轴非法 |
| 拆解边界错但回执通过 | 验收器只统计文件数 | 校验非空文本与人工复核标记 | 文本为空或复核未完成 |
| 候选计划重复“承接自然”模板 | schema 缺事实与证据 | schema 2.1 要求产品卡、原文 evidence、独立说明和评估计数 | 占位 ID、证据不在原文、重复签名 |
| 原文片段被轻改 | 候选未对照正式拆解文件 | material_id 与三类 TXT 精确校验 | ID 或文本不一致 |
| Bridge 补入未知产品事实 | 缺可引用事实集合 | Bridge 只能声明产品卡已有 `fact_ids` | 未知 fact_id |
| 用户选 2 条却执行成 20 条 | 数字未绑定用户原文 | count 与精确 confirmation 同时要求，授权 JSON 绑定容量表哈希 | 原文与数字不一致 |
| 规范、记录与产物漂移 | 缺统一版本/哈希门禁 | `workflow_spec.json` 升至 3.2.1，状态受规范哈希保护 | 旧状态哈希不匹配 |

## 新流程

```text
输入/视频
  → transcription（生成/复用并校验 TXT/SRT）
  → preflight → copy-cleaning → preroll-extract → remove-bgm
  → 文案拆解（人工 ASR/边界复核）
  → 候选重构 schema 2.1（产品事实卡 + 原文证据）
  → 视频拆碎与桥接容量表
  → 用户原文确认桥接数量
  → 初稿、桥接素材、BGM、终稿语义复核
  → 精确混剪
```

三个自动中间阶段都会在成功后写状态；进程中断后从当前状态继续，不重写已经锁定的前置产物。

## 旧项目迁移

1. 备份项目 `日志/` 与 `工作区/`，不得改动用户保存的 `重组文案成品.docx`。
2. 旧 `workflow_state.json` 的版本/规范哈希不匹配时 fail-closed；不要手工改版本或哈希。
3. 已完成的同名 TXT/SRT 可在新项目或明确迁移副本中校验复用，不覆盖。
4. schema 2.0 候选不能直接进入 v3.2.1；重新生成产品卡、证据、事实引用和评估摘要。
5. 旧桥接数量选择不迁移；重新查看容量表并保存用户原文授权。

## 两套互斥验收画像

### environment-onboarding

环境部署、新电脑接入、venv/服务修复和 doctor 验收的唯一入口是根目录 `项目接入指令.txt`，并且它必须是环境任务读取的第一份项目文件。`docs/ENVIRONMENT.md` 只说明契约，不是另一个执行入口。

v3.2.1 的接入闭环新增以下硬门禁：

- local/remote profile 互斥：local 只接受 loopback 与 `Gpu|Cpu`，remote 由用户授权 URL、plan mode=`not_applicable`、脚本 mode=`Any`，且绝不启动本地 SenseVoice；
- 创建 venv 只接受稳定安装的 Python 3.11 X64 base launcher；plan-context helper、writer 与 bootstrap 都代码级拒绝 Hermes/Codex/Agent/project venv并返回 `invalid_launcher`。缺 Python/FFmpeg 时先取得系统安装授权，emergency receipt 不能冒充 formal report；
- URL、ModelScope/BGM cache 绝对路径及请求的 BGM `Cpu|Gpu|Both` 贯穿同一个 32 位小写 AttemptId；计划包、bootstrap、baseline/strict doctor 与报告结果都必须回传同一值。`Both` 要求 CPU/GPU 两个 BGM 环境均通过，GPU 为 active runtime。ambient cache 漂移、模式漂移、并发锁冲突、目标盘预算不足会 fail-closed；
- plan hash 清单、host fingerprint、staging template 和 per-host latest 只由 `write_environment_report.py --emit-plan-context --attempt-id ...` 生成。`plan_context_sha256` 绑定 AttemptId/launcher/host/profile/root/url/mode 和动态 manifest；`context_status=generated` 不是验收；Proceed 后首次写入前必须重算；
- read-only doctor 只记 `observed`/provisional；最小部署使用目标平台 wheel SHA-256 的完整 transitive lock 与 `--require-hashes --only-binary=:all:`，禁止 lock 内 index/marker/include/direct URL，并用只读租约绑定校验到安装，只修复 strict probe 不合格项；
- 正式报告升级为 schema 2.1：逐盘记录创建/缓存预算、部署前后空间与 5 GiB 余量，bootstrap、strict doctor、writer 三方核对同一盘集合；bootstrap/start 操作证据精确绑定 requests、environment keys、created paths、listener/PID；writer 落盘前实时复核磁盘；
- 成功要求 strict doctor exit 0、`overall=pass`、`acceptance_eligible=true`，Controller doctor 与 `run_tests_json.py` 全过，并由正式 writer 持久化 `report_status=passed`；
- latest 是 `日志/environment-deployment/<host_fingerprint>.json`，共享 history 是 `日志/environment_deployment.jsonl`。部署尝试不修改 TODO/CHANGELOG/VALIDATION，因为它们属于项目维护职责；plan manifest 由 helper 动态生成，不写死文件数量；
- 整个 environment-onboarding 禁止上传或处理媒体。

接入计划现还必须声明 `repository_topology`：同机多 Agent、或多机挂载同一共享盘使用 `shared_workspace` 并串行取得同一仓库写锁；异地完整仓库副本使用 `local_replica`，独立接入且不得跨副本复制 venv、缓存、报告或 AttemptId。用户说明只能来自 `environment_onboarding_plan.py --summary`，禁止手写 `implementation_plan.md`、固定 venv 名称或测试数量。

`--summary` 现在还受控输出本次缓存候选、其待 bootstrap/strict doctor 验证状态和“缓存审批不等于部署授权”。用户先只确认缓存路径并生成 `proceed_allowed=true` 的新包，再单独批准 Proceed；`portable/models/` 只是可审计缓存候选，不能被描述为预验证模型或 portable snapshot runtime。

媒体阶段的所有写状态入口（包括回执与恢复日志）从当前主机 passed report 取得 Controller，并在写入前复核报告链；fresh strict doctor 必须使用并回传报告 AttemptId，且 selected 环境/API 与报告一致。不得使用裸/global Python。

### workflow-release-smoke

只有用户明确授权媒体冒烟后，才可在隔离测试项目中使用合成/测试视频验证：

- `--until transcribe` 生成同名 TXT/SRT 和报告；
- 第二次运行复用而不覆盖；
- 单边产物阻断；
- schema 2.0、模板化语义说明、非原文 evidence 被拒绝；
- bridge confirmation 不匹配被拒绝。

release smoke 默认不得使用用户真实素材，也不能替代环境 doctor。

## 剩余边界

静态 API 契约不能证明模型对所有内容的准确率；结构校验也不能发现全部同音错字、品牌名错误或语义遗漏，所以拆解阶段保留人工复核。SenseVoice/BGM 模型升级必须先在独立环境验证包、接口、准确率和回归测试，再更新规范。
