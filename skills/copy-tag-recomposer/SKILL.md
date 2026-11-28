---
name: copy-tag-recomposer
description: Use when the user invokes /文案重构, or a Controller task requests candidate semantic recomposition or final Word semantic review for one outbound-video product.
---

# 文案重构

## 入口

先读取 Controller 任务文件中的 `stage`，只加载对应契约：

| stage | 必读契约 | 唯一产物 |
|---|---|---|
| `candidate-recompose` | `references/candidate-recompose.md` | `工作区/语义组合图.json`、`工作区/重组说明与标签记录.md` |
| `final-semantic-review` | `references/final-semantic-review.md` | `工作区/终稿语义复核.md` |

阶段不属于以上两项时停止并报告任务卡错误。不得执行另一阶段，也不得修改工作流状态、代码或媒体文件。

阶段完成后只回到 Controller；项目命令必须使用正式 `$ControllerPython`，不得发布裸 `python` 或自行推进状态。

## 共享不变量

- 当前累计快照只属于一个产品，不做产品归类猜测或跨产品混用。
- 原文 K、P、CTA 只能按精确素材 ID 使用；Bridge 只能补逻辑。
- Bridge 不得新增价格、规格、赠品、考试时间或地区、课程服务、身份、反馈、销量、通过率、分数、库存、物流等未提供事实。
- K→P 的唯一分类键是逐对 `semantic_judgment.relationship=direct|bridge|unrelated`。分数只作质量记录，标签只作辅助召回。
- 每条理由必须引用当前素材并说明实际承接点或断点。多个素材对存在相同实质时允许共享同一种解释，不得为满足文字差异伪造理由。
- 用户保存后的 `重组文案成品.docx` 是最终混剪唯一文案依据，任何缓存和来源映射都不得覆盖它。

桥接数量选择、候选展开、历史去重、容量计算、Word 生成和状态推进均由 Controller 完成。
