# 标签与模板参考

只在执行文案拆解、重组或交付文件时读取本文件。

## 强制交付规则

- 正式运行必须同时生成 `重组文案成品.docx` 和 `重组说明与标签记录.md`。
- 只生成 Word 或只生成 Markdown 都视为未完成。
- Word 中凡是不是用户原文已有完整表达的内容，都必须使用蓝色字体 `#0070C0` + 浅蓝底纹 `#DDEBF7`。
- 每一处蓝色内容都必须写入 Markdown 的 `## 8. 新增内容清单`。

## 产品定位卡

```yaml
product_card:
  product_name:
  product_category:
  target_exam:
  exam_time:
  core_specs:
  question_types:
  analysis_support:
  gifts:
  core_topics:
  target_audience:
  sales_window:
  price_anchor:
  key_selling_points:
  forbidden_mix:
```

## 模块字段

```yaml
hook_module:
  id:
  source_text:
  emotion_type:
  audience:
  exam_stage:
  urgency_level:
  channel_scene:
  hook_question:
  required_answer:
  source_copy_id:
```

```yaml
product_module:
  id:
  source_text:
  product_scope:
  core_specs:
  analysis_type:
  audience_fit:
  value_angle:
  answer_type:
  strongest_hook_match:
  weak_hook_match:
  source_copy_id:
```

```yaml
cta_module:
  id:
  source_text:
  urgency_level:
  action_type:
  offer_type:
  channel_scene:
  suitable_hook_type:
  suitable_product_type:
  source_copy_id:
```

```yaml
bridge_module:
  id:
  text:
  added_by_skill: true
  reason:
  connects:
    from:
    to:
  source_type: ai_bridge
  word_style: blue_font_light_blue_highlight
```

## 标签词表

情绪类型：

```text
紧迫型
权威争议型
人群喊话型
新手安抚型
反差励志型
放弃唤回型
平和种草型
节奏引导型
考后情绪型
断货稀缺型
```

人群：

```text
全人群
新手小白
有基础强化
冲刺期备考
放弃型考生
考后重启人群
小户型转家庭收纳
办公场景转旅行场景
预算敏感人群
直播间即时购买人群
```

时间节点：

```text
常规期
备考中期
报名后
节假日前
快递停运前
考前 6 周
考前 2 周
考前 1 周
考前最后几天
成绩公布后
新一轮备考启动期
```

催促强度：

```text
强催促
中催促
平和
弱催促
不催促
```

痛点：

```text
时间不够
盲目刷题
不知道重点
复盘困难
看不懂解析
考前焦虑
新手无从下手
题型不熟
节奏不稳
考场容易失误
资料太杂
预算有限
已经想放弃
```

卖点：

```text
题量适配
高频考点
考情研究
题型覆盖
热点覆盖
视频解析
文字解析
答案单独成册
难题标注
小白友好
训练节奏
模考适应
答题卡适应
官方出品
教研积累
性价比
赠品福利
```

渠道场景：

```text
直播间开场
直播间中段
短视频前 3 秒
短视频挂车
图文种草
评论区回复
私信转化
达人开箱
经验分享
考前提醒
节日促销
```

## 常见 K-P 承接

| 钩子类型 | 钩子问题 | 产品信息必须承接 |
| --- | --- | --- |
| 时间紧迫型 | 为什么现在不买或不练会来不及？ | 训练节奏、快速上手、考前模拟、复盘效率 |
| 节点稀缺型 | 为什么这个节点必须下单？ | 快递停运、赠品限时、考前窗口、到手即练 |
| 权威争议型 | 为什么这套值得信？ | 官方背书、教研积累、考情研究、题型同频 |
| 新手小白型 | 基础差能不能用？ | 解析清楚、难题标注、逐项分析、入门友好 |
| 反差励志型 | 为什么别人能进步？ | 一周一测、模考习惯、查缺补漏、复盘方法 |
| 放弃唤回型 | 现在开始还值不值得？ | 高频考点、低门槛重启、系统训练、最后窗口 |
| 平和种草型 | 这东西值不值得买？ | 规格、性价比、解析、纸质套卷、适用人群 |
| 节奏引导型 | 应该按什么节奏练？ | 每天一套、模块复盘、训练计划、答题节奏 |
| 考后情绪型 | 下一轮应该怎么重新开始？ | 查缺补漏、系统复盘、重新规划、低压力重启 |

## Markdown 模板

````markdown
# 重组说明与标签记录

## 1. 任务说明

本次任务基于用户提供的已验证文案进行标签化拆解与重组。

Word 文档只输出最终可使用的纯文案。

Word 中：
- 黑色正文 = 用户原文素材重组
- 蓝色字体 + 浅蓝底纹 = Skill 额外新增内容

## 2. 输入文案概况

- 输入文案数量：
- 涉及产品数量：
- 是否跨产品：
- 用户指定目标：
- 输出文案数量：

## 3. 产品分组

### 产品 A

- 产品名称：
- 文案数量：
- 主要场景：

## 4. 产品定位卡

```yaml
product_card:
  product_name:
  target_exam:
  core_specs:
  analysis_support:
  gifts:
  target_audience:
  sales_window:
  key_selling_points:
```

## 5. 标签体系说明

本次使用的标签包括：情绪类型、人群定向、时间节点、催促强度、痛点类型、卖点类型、渠道场景、承接问题、回答类型。

## 6. 标签化素材库

### 6.1 钩子池 K

| ID | 原文片段 | 情绪类型 | 人群 | 时间节点 | 催促强度 | Hook Question |
| -- | ---- | ---- | -- | ---- | ---- | ------------- |

### 6.2 产品信息池 P

| ID | 原文片段 | 产品范围 | 核心卖点 | Answer Type | 适配人群 |
| -- | ---- | ---- | ---- | ----------- | ---- |

### 6.3 CTA 引导池

| ID | 原文片段 | 行动类型 | 催促强度 | 适配场景 |
| -- | ---- | ---- | ---- | ---- |

### 6.4 Bridge 新增池

| ID | 新增内容 | 连接对象 | 新增原因 |
| -- | ---- | ---- | ---- |

## 7. 重组记录

| 文案编号 | 组合结构 | 使用 K | 使用 P | 使用 CTA | 是否新增 Bridge | 承接评分 |
| ---- | ---- | ---- | ---- | ------ | ----------- | ---- |

## 8. 新增内容清单

| 文案编号 | 新增位置 | 新增类型 | 新增内容 | 新增原因 |
| ---- | ---- | ---- | ---- | ---- |

## 9. 承接校验报告

| 文案编号 | Hook Question | Product Answer | 承接评分 | 校验结果 | 处理方式 |
| ---- | ------------- | -------------- | ---- | ---- | ---- |

## 10. 弱承接修复说明

| 文案编号 | 原问题 | 修复方式 | Bridge 内容 |
| ---- | --- | ---- | --------- |

## 11. 未使用素材说明

| 素材 ID | 未使用原因 |
| ----- | ----- |

## 12. 后续裂变建议

- 可继续扩展的钩子方向：
- 可继续补充的产品信息方向：
- 可继续测试的人群方向：
- 可继续测试的 CTA 方向：
````

## 交付前自检

```text
[ ] Word 是否只包含最终文案？
[ ] Word 是否没有分析说明？
[ ] Word 是否没有标签表？
[ ] Word 是否没有承接评分？
[ ] Word 中新增内容是否全部标蓝？
[ ] MD 中是否记录了所有新增内容？
[ ] MD 中是否说明了新增原因？
[ ] MD 文件是否已经实际写入磁盘？
[ ] K 和 P 是否完成承接校验？
[ ] P 和 CTA 是否完成转化校验？
[ ] 是否避免跨产品混用？
[ ] 是否避免新增用户没有提供的事实？
[ ] 是否生成了两个文件？
[ ] 是否运行了 `scripts/validate_deliverables.py` 并通过？
```
