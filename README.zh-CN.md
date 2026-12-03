# 出单视频智能工作流

**把授权短视频素材拆成有来源证据的内容片段，再重组为可复用、可追溯的带货视频。**

面向电商团队的本地优先 Windows GPU 工作流。它不是随机拼接素材，而是围绕字幕证据、Hook / Product / CTA 语义拆解、素材复用、人工审稿和确定性混剪建立一条可重复执行的生产链路。

[English README](README.md) · [![许可证：MPL-2.0](https://img.shields.io/badge/License-MPL--2.0-blue.svg)](LICENSE) · [v5.3.0 正式发布](https://github.com/rizetngan/short-video-sales-workflow/releases/tag/v5.3.0) · [技术架构](docs/ARCHITECTURE.md) · [安装说明](docs/INSTALLATION.md) · [规则配置](docs/CONFIGURATION.md)

![出单视频智能工作流生产架构图](docs/short-video-production-flow.svg)


## 互动演示

[**在线体验**](https://rizetngan.github.io/short-video-sales-workflow/) · [查看 Demo 源码](demo/index.html) · [Pages 部署状态](https://github.com/rizetngan/short-video-sales-workflow/actions/workflows/demo-pages.yml)

按「素材拆解 → 脚本重组 → 成片结果」浏览。点击一句可定位成片、核对原片与独立时间码；成片页提供 MP4 和来源清单。从三条整片开始，读取随包的分段文案和时码，按样例规则重组脚本，再由浏览器按脚本拼接原片段，生成可下载的 MP4。样片无口播，不提供实时语音转写或任意视频上传；本地 Controller 与 GPU 生产工作流保持不变。

下载完整演示目录后可直接打开 `demo/index.html`。[旧版手动剪辑台](demo/manual.html)仍保留。

## 核心能力

- **同源字幕切片**：Hook、Product、CTA 片段绑定原视频和字幕证据，不按固定时间比例猜测内容。
- **语义关系图**：分析不同素材片段之间的内容关系，生成可控的桥接文案建议。
- **可复用素材库**：跨批次积累商品素材，并过滤历史核心内容重叠。
- **人工控制**：选择桥接数量，在 Word 中编辑重组文案，再进入最终混剪。
- **确定性执行**：Controller 校验各阶段产物、记录任务状态，并通过精确 FFmpeg manifest 组装成片。
- **断点续跑**：阶段产物和任务状态可追踪，异常后按工作流约定恢复。

## 生产流程

1. 导入拥有使用权的视频素材。
2. 转写语音，建立 TXT / SRT 字幕证据。
3. 根据内容语义拆分 Hook、Product、CTA 片段，并保留原始来源。
4. 将片段沉淀到商品素材库，建立语义关系图并检查历史素材重叠。
5. 选择桥接数量，生成可编辑的 Word 重组文案。
6. 人工审核文案，补充所需桥接视频与背景音乐。
7. 根据精确执行清单调用 FFmpeg，输出最终 MP4 和来源映射。

## 环境要求

- Windows 10/11 x64。
- NVIDIA GPU 与兼容的驱动 / CUDA 环境。
- Python 3.11 x64。
- FFmpeg / FFprobe，且包含 libx264 与 AAC 编码器。
- 已安装并完成登录的 Codex CLI。
- 新环境约需 36 GiB 可用空间用于环境、依赖和模型缓存，不含媒体输入与输出。

## 安装

克隆仓库并进入目录：

```powershell
git clone https://github.com/rizetngan/short-video-sales-workflow.git
cd short-video-sales-workflow
```

按照 [安装说明](docs/INSTALLATION.md) 安装官方 Python 3.11、FFmpeg、NVIDIA 驱动及 Codex CLI，然后运行：

```powershell
.\scripts\install.ps1 -PythonLauncher "C:\Path\To\Python311\python.exe"
```

环境安装完成后，必须运行 GPU Doctor 并取得当前电脑的 `status=passed` 环境回执。完整路径约束、环境验收和故障恢复规则见[项目接入指令](项目接入指令.txt)。

## 使用方式

每个商品使用独立项目目录，只放入自己拥有或已获授权的视频素材：

```text
Product-A/
  输入/视频/
  copy-rules.json  # 可选：品牌词典与文案规则
```

启动工作流：

```powershell
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A"
```

流程会在桥接容量表处停下来，等待你选择桥接数量：

```powershell
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A" -BridgeCount 2
```

打开并编辑 `工作区/重组文案成品.docx`，准备实际桥接素材和背景音乐，分别放入 `素材/桥接视频/` 与 `素材/BGM/`，确认后继续：

```powershell
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A" -Continue
```

## 使用 Agent 完成环境接入

将以下任务交给能够操作 Windows 电脑、访问本地仓库的编码 Agent：

```text
请在这台 Windows x64 电脑接入出单视频智能工作流 v5.2.0。

1. 先阅读 AGENTS.md、docs/INSTALLATION.md、docs/CONFIGURATION.md、docs/VALIDATION.md 和“项目接入指令.txt”。
2. 检查 Windows x64、NVIDIA GPU 与驱动、Python 3.11 x64、FFmpeg/FFprobe，以及已经登录的 Codex CLI。禁止用 CPU 或远程服务降级替代。
3. 所有路径必须从当前电脑实际解析出的仓库根目录派生。不要复制其他电脑的虚拟环境、模型缓存、环境回执或绝对路径。
4. 使用批准的 Python 3.11 解释器执行文档中的 GPU 环境接入，再用相同路径运行 scripts/doctor_gpu.ps1。
5. 只有 Doctor 返回 status=passed，并写入当前电脑的环境回执，才算环境接入成功。仅有目录、venv 或端口监听不构成成功证据。
6. 环境接入期间不要读取、转写、切片、混剪或处理任何媒体。保留已有环境、缓存、日志和产物。
7. 汇报 Doctor 结果、回执路径、Controller/SenseVoice/BGM Python 路径及下一步；等待我确认后再开始真实媒体项目。
```

Agent 只负责完成环境接入和验收，不应在接入阶段擅自处理媒体。

## 产物

每个商品项目会生成独立工作区，包含：

- 与原视频对应的 MP4 / SRT 语义切片。
- 素材库与语义关系图。
- 素材容量表和桥接文案。
- 可编辑 Word 重组文案。
- 精确 FFmpeg manifest。
- 最终 MP4、来源映射和工作流日志。

## 数据与运行边界

媒体处理在本机执行。语义阶段使用已配置的 Codex 模型服务，可能向该服务发送来源文本或任务上下文，因此不是完全离线产品。模型文件和私人业务数据不包含在 Git 源码中。

只处理自己拥有或已获授权的素材。不要将客户素材、账号凭据、未公开商品资料或生成成品提交到公开仓库。

## 验收与文档

v5.2.0 已作为正式公开版本发布。生产硬件验收与当前验证范围见：

- [验证说明](docs/VALIDATION.md)
- [技术架构](docs/ARCHITECTURE.md)
- [安装说明](docs/INSTALLATION.md)
- [配置说明](docs/CONFIGURATION.md)
- [工作流规范](WORKFLOW.md)
- [环境接入指令](项目接入指令.txt)
- [恢复手册](RECOVERY_RUNBOOK.md)

## 开源协议

本项目第一方源代码、脚本、工作流定义和配置采用 [MPL-2.0](LICENSE)，原创文档文字与说明性流程图采用 [CC BY 4.0](CONTENT-LICENSE)。第三方 wheel、模型权重、FFmpeg、Python 运行时、源视频和音乐仍遵循各自授权，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。v5.2.0 Release 及此前 Tag 仍按原 Apache-2.0 条款授权。

## ?????

Agent ???????????????????`python scripts/release_update.py --check`???????? `python scripts/release_update.py --apply vX.Y.Z`??????????????????? Git ???????????????????????????????????????????????????????????? Agent ???
