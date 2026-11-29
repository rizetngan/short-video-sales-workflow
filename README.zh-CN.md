# 出单视频智能工作流

面向短视频电商团队的 AI Agent + 本地媒体处理工具。用已有授权素材，从语音转写、文案拆解到语义重组和精确混剪，持续沉淀可复用素材库，而不是随机拼接视频。

**核心能力：** 同源字幕切片、Hook / Product / CTA 拆解、语义关系图、桥接数量选择、累计素材去重、可编辑 Word 终稿、断点续跑与成片追溯。

[English README](README.md) · [v5.2.0 正式发布](https://github.com/rizetngan/short-video-sales-workflow/releases/tag/v5.2.0) · [技术架构](docs/ARCHITECTURE.md) · [安装说明](docs/INSTALLATION.md) · [规则配置](docs/CONFIGURATION.md)

![出单视频智能工作流架构图](docs/short-video-production-flow.svg)

## 使用方式

在 Windows x64/NVIDIA GPU 电脑安装 Python 3.11、FFmpeg 和已登录的 Codex CLI。详细流程见 [项目接入指令.txt](项目接入指令.txt)。

```powershell
.\scripts\install.ps1 -PythonLauncher "C:\Path\To\Python311\python.exe"
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A"
```

将授权的视频放入独立项目文件夹的 `输入/视频/`；不需要把素材复制到代码仓库。可复制示例规则至项目根目录的 `copy-rules.json` 配置自己的品牌词典。每个项目只管理同一商品的素材。

自动流程停在桥接容量表后，选择桥接数量：

```powershell
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A" -BridgeCount 2
```

编辑并保存 `工作区/重组文案成品.docx`，准备实际桥接素材与音乐，放入 `素材/桥接视频/` 和 `素材/BGM/`，继续：

```powershell
.\scripts\run.ps1 -Project "D:\VideoProjects\Product-A" -Continue
```

成片输出于 `素材/成片/`，来源映射、语义报告、工作流日志和执行配方保留在项目目录。

本地执行语音转写和媒体处理；语义阶段使用 Codex 配置的模型服务。首发仅 Windows NVIDIA GPU，v5.2.0 已作为正式公开版本发布；生产硬件验收记录见 [验证说明](docs/VALIDATION.md)。
