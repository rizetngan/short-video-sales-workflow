---
name: copy-tag-decomposer
description: Use when the user invokes /文案拆解, or asks to split 文案汇总.docx / marketing copy collections into 开头钩子, 产品信息, and 下单引导 folders with a decomposition report.
---

# Copy Tag Decomposer

## Overview

将 `文案汇总.docx` 或用户指定的文案合集拆解为三个素材池：

1. `开头钩子`
2. `产品信息`
3. `下单引导`

每条原始文案按实际存在的角色写入对应文件夹，并附上 `拆解报告.md` 与 `文案拆解来源映射.json`。本 skill 只做拆解和归档，不做文案重构、不新增桥接句、不做合规改写，除非用户另行要求。

## Output Location

优先使用用户指定的三个文件夹路径。

如果用户没有指定路径，就在原始 `文案汇总.docx` 所在目录下创建：

```text
开头钩子/
产品信息/
下单引导/
拆解报告.md
文案拆解来源映射.json
```

如果用户只指定一个输出根目录，则在该根目录下创建上述三个子文件夹。

## Workflow

1. 定位输入文件，默认文件名为 `文案汇总.docx`。
2. 使用 `scripts/extract_docx_text.py` 抽取 Word 正文，保留段落顺序。
3. 识别每条完整文案的边界。优先按标题、编号、空行分组；如果没有明确分隔，按语义完整性分组。
4. 将每条文案拆成三段：`开头钩子`、`产品信息`、`下单引导`。
5. 生成结构化 JSON，字段必须包含 `copy_id`、`source_id`、`hook`、`product_info`、`cta`、`notes`。`source_id` 必须取自 Word 中该文案的来源标题，并与原视频 basename 对应；不得写 `文案汇总.docx` 等容器文件名。
6. 使用 `scripts/write_decomposition.py` 写入三个文件夹、`拆解报告.md` 和 `文案拆解来源映射.json`。
7. 抽检来源映射：每个 `copy_id` 只有一个 `source_id`，映射声明的角色与实际 TXT 文件逐项一致。

## Splitting Rules

`开头钩子`：放吸引注意力、制造痛点、提出问题、喊话人群、制造紧迫感的开头内容。通常在文案最前面，回答“为什么用户要继续看”。

`产品信息`：放产品名称、规格、卖点、题型、适用人群、使用方法、解析形式、赠品、背书、训练路径等内容。只放原文已有信息，不新增事实。

`下单引导`：放行动指令、购买入口、领取福利、左下角/小黄车/直播间下单、现在入手、抓紧安排等转化内容。

如果某条文案缺少某一段，只在报告和来源映射的 `missing_roles` 中记录“缺失”。不得把 `[原文未明确出现]` 或其他占位文本写入可执行素材目录。

## File Naming

默认使用三位编号：

```text
文案001.txt
文案002.txt
文案003.txt
```

每个文件只放对应部分正文，不写标签解释。报告中再记录来源、拆分依据和异常。

## Report Contract

`拆解报告.md` 必须包含：

```markdown
# 文案拆解报告

## 1. 任务信息
## 2. 输出路径
## 3. 拆解统计
## 4. 拆解明细
## 5. 缺失与异常
## 6. 自检清单

- [x] 人工复核拆分边界
- ASR 错字与边界异常：逐条记录；没有时明确写“未发现”。
```

拆解明细表至少包含：

```markdown
| 编号 | 来源 | 开头钩子摘要 | 产品信息摘要 | 下单引导摘要 | 异常 |
|---|---|---|---|---|---|
```

## Scripts

Extract DOCX text:

```powershell
& $ControllerPython -B scripts/extract_docx_text.py "文案汇总.docx" -o "文案汇总.extracted.txt"
```

Write decomposed outputs from JSON:

```powershell
& $ControllerPython -B scripts/write_decomposition.py decomposition.json --source "文案汇总.docx" --source-map "工作区/文案拆解来源映射.json"
```

Optional output paths:

```powershell
& $ControllerPython -B scripts/write_decomposition.py decomposition.json --source "文案汇总.docx" --root "输出目录"
& $ControllerPython -B scripts/write_decomposition.py decomposition.json --source "文案汇总.docx" --hook-dir "开头钩子目录" --product-dir "产品信息目录" --cta-dir "下单引导目录"
```

JSON example:

```json
[
  {
    "copy_id": "文案001",
    "source_id": "demo_001",
    "hook": "还在为桌面杂乱发愁吗？",
    "product_info": "这款收纳盒带有三个独立隔层。",
    "cta": "左下角入手，从今天开始告别迷茫。",
    "notes": ""
  }
]
```

## Final Checklist

- 已读取 `文案汇总.docx`，并确认正文可读。
- 已按原文顺序拆出每条文案。
- 每个真实段落都有对应角色输出文件；缺失角色只记录，不生成占位素材。
- `文案拆解来源映射.json` 中 `source_id` 与原视频 basename 一一对应。
- 未做重构、未新增桥接句、未新增产品事实。
- 报告已包含精确文本 `- [x] 人工复核拆分边界`，且不是由脚本在未读正文时自动勾选。
- 已生成 `拆解报告.md`。
- 已生成 `文案拆解来源映射.json`。
