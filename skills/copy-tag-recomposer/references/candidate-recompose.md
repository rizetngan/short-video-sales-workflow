# 候选语义重构契约

## 目标

读取 `工作区/累计素材库/重构输入快照.json` 中全部有效 K、P、CTA 和可复用 Bridge，为 Controller 提供完整、精简、可执行的语义关系图。模型不生成 Word、不计算成片数量、不选择最终组合。

## 判断顺序

1. 提取唯一 `product_id`、`product_card` 和带稳定 `fact_id` 的原文事实。
2. 覆盖全部 Hook 无向素材对，判断 `compatible|redundant|conflict`。每项引用双方原文；三 Hook 组合要求任意两两 compatible。
3. 覆盖全部 K×P。每项只产生一个 `relationship`：
   - `direct`：P 能直接回答 K；
   - `bridge`：双方有关联，且需要一个不新增事实的 Bridge；
   - `unrelated`：现有素材无法形成真实承接。
4. 覆盖全部 P×CTA，记录 1–5 分和当前素材理由；4–5 分才能进入候选。
5. 仅为 `relationship=bridge` 的 K→P 写一个最终 Bridge。直接和无关配对不写 Bridge 草稿。

## K→P 最小字段

每项包含：

```json
{
  "hook_id": "K-文案001",
  "product_id": "P-文案001",
  "score": 4,
  "reason": "引用当前两段内容说明承接结果",
  "hook_evidence": "当前 Hook 原文子串",
  "product_evidence": "当前产品原文子串",
  "semantic_judgment": {
    "relationship": "direct",
    "hook_meaning": "当前 Hook 实际提出的问题",
    "product_meaning": "当前产品段实际回答的内容",
    "semantic_gap": "直接成立时写已闭合的承接点；否则写具体断点",
    "verdict_reason": "为什么得到该 relationship"
  }
}
```

理由文本允许重复真实实质，但 `hook_evidence`、`product_evidence` 和具体断点必须对应当前素材。不得以改写措辞制造虚假差异。

## Bridge 最小字段

`coverage_audit.bridge_reviews` 只包含 `relationship=bridge` 的素材对：

```json
{
  "hook_id": "K-文案001",
  "product_id": "P-文案003",
  "bridge": {
    "bridge_id": "B-001",
    "text": "最终桥接句",
    "fact_ids": ["F-001"],
    "bridge_gap": "当前 K 与 P 的实际断点",
    "bridge_target": "Bridge 必须引向的产品回答",
    "bridge_fit_reason": "为何同时承接 K 并引出 P",
    "unsupported_inferences": []
  }
}
```

同一断点和同一桥接文本复用同一个 `bridge_id`。不同断点独立判断。无法在事实边界内形成 Bridge 时，将该 K→P 判为 `unrelated` 并写真实原因。

## 输出

`语义组合图.json` 使用 `schema_version=1.0`，至少包含：

- `product_id`、`product_card`、`source_facts`；
- 全部实际素材 ID；
- 完整 `hook_to_hook`、`k_to_p`、`p_to_cta`；
- 仅含最终 Bridge 的 `bridge_reviews`；
- 可选的 `semantic_taxonomy`、`material_semantics`。

Controller 根据关系图确定性展开 1–3 个 Hook 的全部合格有序排列，只用最后一个 Hook 裁决 K→P，再执行 `<60%` 核心素材重复度、历史去重和桥接容量计算。

`重组说明与标签记录.md` 简洁记录产品事实、分类口径、被判为 unrelated 的真实原因和 Bridge 清单。无需复述每个 JSON 字段，也不生成 `zero_bridge_review`。
