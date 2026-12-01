# 历史建筑巡检构件—表面变化归属离线工具

纯 Python 3 标准库实现的本地离线命令行工具。读取带测绘编号的巡检分句文本、
构件类型词典与变化触发词表，输出：

- 构件实例—表面变化事件归属台账（`ledger.json`）
- 歧义/待定复核清单（`ambiguity_review.json`）
- 分句边界差异与词表版本差异报告（`segmentation_diff_report.json`）

## 运行环境

- Linux / WSL Ubuntu，Python 3.8+（样本机已在 Python 3.14 验证）
- 仅使用标准库，无需安装任何第三方包

## 目录结构

```
heritage_inspect/          工具源码
  textmap.py               原文归一化、段落识别、字符偏移映射
  segmenter.py             全角标点重新分句与标注差异核对
  lexicons.py              词表/实例/标注加载
  mentions.py              构件、回指、变化触发词扫描与区间去重
  attributes.py            位置/范围/程度属性论元句内抽取
  attribution.py           话题延续打分、回指候选评分与阈值拒判
  pipeline.py              流水线、版本对比、台账汇总与对账
  reporting.py、cli.py     JSON 写出与命令行入口
samples/batch_demo/        固定样本目录（UTF-8）
tests/test_pipeline.py     18 项验收测试
out/                       运行输出目录
```

## 命令行用法

```bash
python3 -m heritage_inspect \
  --sample-dir samples/batch_demo \
  --trigger-version 2026.1 \
  --component-version 2025.1 \
  --terms-version 2026.1 \
  --compare-trigger-version 2025.1 \
  --compare-component-version 2026.1 \
  --output-dir out/demo
```

参数说明：

- `--sample-dir`：样本目录，需包含 `records/` 与 `lexicons/`。
- `--trigger-version` / `--component-version`：本批触发词表与构件词典版本，必填。
- `--terms-version`：属性词表版本，默认与触发词表版本一致。
- `--compare-*-version`：可选历史版本，用于跨批次版本差异标注。
- `--gap-threshold`：唯一最高分与次高分的裁决分差阈值，默认 `1.5`。
- `--topic-window`：省略主语/回指回看的最近分句数，默认 `5`。

也可以直接运行 `bash run_demo.sh`，它会生成示例输出并执行全部测试。

## 处理流程与业务要求对应

1. **分句核对**：`textmap.TextMap` 先剥离空格、制表符、换行与全角空白，
   保留规范偏移到原文字符位置（1 基闭区间）的映射与段落边界；
   `segmenter.compare_annotation` 逐句比对人工标注，列出每处差异区间。
2. **变化提及**：`mentions.scan_change_mentions` 按“长串优先、区间唯一”
   扫描开裂、空鼓、剥落、返潮四类触发词及近义规则（如“竖向细裂”“轻微起壳”
   “油饰起皮”“柱脚返潮”），输出类型、偏移与 `match_source`/`rule_id`；
   同一字符区间不会被记为两个类型。
3. **属性论元**：`attributes.extract_attributes` 只在事件所在分句内抽取
   位置（方位词 + 测绘编号）、范围（长度/宽度/面积等）与程度，
   缺失类别显式写为 `未述`，不跨分句拼接。
4. **省略主语句**：`attribution.Attributor` 维护最近窗口内的构件提及序列，
   按句间距离、最近话题、提及频次、同段落、类型一致性打分，
   并记录依据句序号、构件编号与话题延续分。
5. **回指裁决**：对“该柱/其柱脚/此处”等，先按构件类型条目的回指/别名集合
   筛选，再对候选打分；只有唯一最高分且分差达到阈值才裁决，否则降级待定。
6. **歧义拒判**：同句多编号冲突、最高分并列、分差不足、无候选等情况
   一律进入复核清单，附候选编号、各项得分、拒判原因与相邻已归属事件引证，
   不强行指派。
7. **版本继承与差异**：台账表头记录触发词、构件词典、属性词三套版本；
   跨版本重跑后，同一事件若变化类型、构件类型或归属实例变化，
   会在对应构件台账行标注 `version_differences`。
8. **汇总对账**：按构件编号 × 变化类型计数，每个计数附来源事件偏移；
   待定事件不计数并单独统计，`reconciliation.balanced` 保证
   事件总数 = 已计数 + 未计数。

## 打分模型

候选总分由下列分量组成（权重见 `attribution.DEFAULT_WEIGHTS`，可在代码中集中调整）：

- `recency`：句间距离越近分越高（`1/距离`）。
- `last_topic`：窗口内最近一个被点名构件获得话题延续分。
- `frequency`：窗口内提及次数。
- `same_paragraph` / `cross_paragraph_penalty`：同段落加分、跨段落扣分。
- `type_affinity`：回指词与构件类型条目的回指/别名集合一致时加分。
- `type_conflict_penalty`：回指类型与候选构件类型冲突时扣分（软惩罚，不剔除候选）。

句内出现唯一带编号构件时直接归属（10 分显式提及）；同句出现多个编号构件
直接判为归属冲突，不参与打分。

## 输出对账示例

固定样本在默认参数下产生 15 个变化事件：14 个已归属计入台账，
1 个同句双构件冲突事件待定；`reconciliation` 恒为平衡状态。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖归一化偏移、段落边界、标注差异、近义触发词、区间去重、
三类属性与“未述”、省略主语/回指归属、跨段落回指、强制拒判、
版本差异标注以及计数对账，共 18 个用例。
