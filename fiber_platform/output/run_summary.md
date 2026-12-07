# 纤维检索平台离线投放运行摘要

- 随机种子：`20261208`；台账版本：`1`
- 材料数：57；抽取完全命中真值：57
- 场景数：4；批次总数：16；接受：14；拒绝：2
- 异常记录：7 条；业务码分布：{'E_BUDGET_ZERO': 1, 'E_BUDGET_NEGATIVE': 1, 'E_EMPTY_TEXT': 1, 'E_MISSING_ID': 1, 'E_GRADE_UNRESOLVED': 1, 'E_HIERARCHY_MISSING': 1, 'E_HIERARCHY_LABEL_INVALID': 1}

## 预算账目对账

| 批次 | 状态 | 预算 | 消耗 | 剩余 | 探索位 | 竞争位 | 条目数 | 对账 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| MAIN-B01 | ACCEPTED | 10 | 10.0 | 0.0 | 10 | 6 | 16 | ✓ |
| MAIN-B02 | ACCEPTED | 10 | 10.0 | 0.0 | 10 | 6 | 16 | ✓ |
| MAIN-B03 | ACCEPTED | 8 | 8.0 | 0.0 | 8 | 6 | 14 | ✓ |
| MAIN-B04 | ACCEPTED | 8 | 8.0 | 0.0 | 8 | 6 | 14 | ✓ |
| MAIN-B05 | ACCEPTED | 6 | 6.0 | 0.0 | 6 | 6 | 12 | ✓ |
| MAIN-B06 | ACCEPTED | 6 | 6.0 | 0.0 | 6 | 6 | 12 | ✓ |
| TIGHT-B01 | ACCEPTED | 1 | 1.0 | 0.0 | 1 | 2 | 3 | ✓ |
| TIGHT-B02 | ACCEPTED | 1 | 1.0 | 0.0 | 1 | 2 | 3 | ✓ |
| TIGHT-B03 | ACCEPTED | 1 | 1.0 | 0.0 | 1 | 2 | 3 | ✓ |
| TIGHT-B04 | ACCEPTED | 1 | 1.0 | 0.0 | 1 | 2 | 3 | ✓ |
| TIGHT-B05 | ACCEPTED | 1 | 1.0 | 0.0 | 1 | 2 | 3 | ✓ |
| TIGHT-B06 | ACCEPTED | 1 | 1.0 | 0.0 | 1 | 2 | 3 | ✓ |
| EDGE-B00 | REJECTED | 0 | 0.0 | 0.0 | 0 | 0 | 0 | ✓ |
| EDGE-BN1 | REJECTED | -3 | 0.0 | -3.0 | 0 | 0 | 0 | ✓ |
| EDGE-B01 | ACCEPTED | 2 | 2.0 | 0.0 | 2 | 4 | 6 | ✓ |
| FAULT-B01 | ACCEPTED | 8 | 8.0 | 0.0 | 8 | 16 | 24 | ✓ |

## 层级覆盖（各场景末端）

- `MAIN` PAN基高强碳纤维 (`CARBON_PAN_HS`): 覆盖 8/8 （覆盖率 1.00），连续未覆盖 0 批
- `MAIN` PAN基高模碳纤维 (`CARBON_PAN_HM`): 覆盖 4/4 （覆盖率 1.00），连续未覆盖 1 批
- `MAIN` PAN基大丝束碳纤维 (`CARBON_PAN_LT`): 覆盖 4/4 （覆盖率 1.00），连续未覆盖 0 批
- `MAIN` 沥青基碳纤维 (`CARBON_PITCH`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 2 批
- `MAIN` 对位芳纶 (`ARAMID_PARA`): 覆盖 6/7 （覆盖率 0.86），连续未覆盖 0 批
- `MAIN` 间位芳纶 (`ARAMID_META`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 0 批
- `MAIN` 连续玄武岩纤维 (`BASALT_CONT`): 覆盖 4/5 （覆盖率 0.80），连续未覆盖 1 批
- `MAIN` 玄武岩短切纤维 (`BASALT_CHOP`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 0 批
- `MAIN` 高强高模超高分子量聚乙烯纤维 (`UHMWPE_HM`): 覆盖 5/5 （覆盖率 1.00），连续未覆盖 0 批
- `MAIN` 无碱E玻璃纤维 (`GLASS_E`): 覆盖 5/6 （覆盖率 0.83），连续未覆盖 0 批
- `MAIN` 高强S玻璃纤维 (`GLASS_S`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 1 批
- `MAIN` 中碱C玻璃纤维 (`GLASS_C`): 覆盖 2/3 （覆盖率 0.67），连续未覆盖 2 批
- `MAIN` 高模PBO纤维 (`PBO_HM`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 0 批
- `TIGHT` PAN基高强碳纤维 (`CARBON_PAN_HS`): 覆盖 1/8 （覆盖率 0.12），连续未覆盖 4 批
- `TIGHT` PAN基高模碳纤维 (`CARBON_PAN_HM`): 覆盖 1/4 （覆盖率 0.25），连续未覆盖 2 批
- `TIGHT` PAN基大丝束碳纤维 (`CARBON_PAN_LT`): 覆盖 0/4 （覆盖率 0.00），连续未覆盖 6 批
- `TIGHT` 沥青基碳纤维 (`CARBON_PITCH`): 覆盖 1/3 （覆盖率 0.33），连续未覆盖 1 批
- `TIGHT` 对位芳纶 (`ARAMID_PARA`): 覆盖 1/7 （覆盖率 0.14），连续未覆盖 3 批
- `TIGHT` 间位芳纶 (`ARAMID_META`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 6 批
- `TIGHT` 连续玄武岩纤维 (`BASALT_CONT`): 覆盖 0/5 （覆盖率 0.00），连续未覆盖 6 批
- `TIGHT` 玄武岩短切纤维 (`BASALT_CHOP`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 6 批
- `TIGHT` 高强高模超高分子量聚乙烯纤维 (`UHMWPE_HM`): 覆盖 1/5 （覆盖率 0.20），连续未覆盖 0 批
- `TIGHT` 无碱E玻璃纤维 (`GLASS_E`): 覆盖 0/6 （覆盖率 0.00），连续未覆盖 6 批
- `TIGHT` 高强S玻璃纤维 (`GLASS_S`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 6 批
- `TIGHT` 中碱C玻璃纤维 (`GLASS_C`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 6 批
- `TIGHT` 高模PBO纤维 (`PBO_HM`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 0 批
- `BUDGET_EDGE` PAN基高强碳纤维 (`CARBON_PAN_HS`): 覆盖 2/8 （覆盖率 0.25），连续未覆盖 0 批
- `BUDGET_EDGE` PAN基高模碳纤维 (`CARBON_PAN_HM`): 覆盖 0/4 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` PAN基大丝束碳纤维 (`CARBON_PAN_LT`): 覆盖 0/4 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 沥青基碳纤维 (`CARBON_PITCH`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 对位芳纶 (`ARAMID_PARA`): 覆盖 1/7 （覆盖率 0.14），连续未覆盖 0 批
- `BUDGET_EDGE` 间位芳纶 (`ARAMID_META`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 连续玄武岩纤维 (`BASALT_CONT`): 覆盖 0/5 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 玄武岩短切纤维 (`BASALT_CHOP`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 高强高模超高分子量聚乙烯纤维 (`UHMWPE_HM`): 覆盖 0/5 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 无碱E玻璃纤维 (`GLASS_E`): 覆盖 0/6 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 高强S玻璃纤维 (`GLASS_S`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 中碱C玻璃纤维 (`GLASS_C`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `BUDGET_EDGE` 高模PBO纤维 (`PBO_HM`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 0 批
- `INGEST_FAULTS` PAN基高强碳纤维 (`CARBON_PAN_HS`): 覆盖 8/8 （覆盖率 1.00），连续未覆盖 0 批
- `INGEST_FAULTS` PAN基高模碳纤维 (`CARBON_PAN_HM`): 覆盖 4/4 （覆盖率 1.00），连续未覆盖 0 批
- `INGEST_FAULTS` PAN基大丝束碳纤维 (`CARBON_PAN_LT`): 覆盖 1/4 （覆盖率 0.25），连续未覆盖 0 批
- `INGEST_FAULTS` 沥青基碳纤维 (`CARBON_PITCH`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 0 批
- `INGEST_FAULTS` 对位芳纶 (`ARAMID_PARA`): 覆盖 4/7 （覆盖率 0.57），连续未覆盖 0 批
- `INGEST_FAULTS` 间位芳纶 (`ARAMID_META`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `INGEST_FAULTS` 连续玄武岩纤维 (`BASALT_CONT`): 覆盖 0/5 （覆盖率 0.00），连续未覆盖 1 批
- `INGEST_FAULTS` 玄武岩短切纤维 (`BASALT_CHOP`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `INGEST_FAULTS` 高强高模超高分子量聚乙烯纤维 (`UHMWPE_HM`): 覆盖 1/5 （覆盖率 0.20），连续未覆盖 0 批
- `INGEST_FAULTS` 无碱E玻璃纤维 (`GLASS_E`): 覆盖 0/6 （覆盖率 0.00），连续未覆盖 1 批
- `INGEST_FAULTS` 高强S玻璃纤维 (`GLASS_S`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `INGEST_FAULTS` 中碱C玻璃纤维 (`GLASS_C`): 覆盖 0/3 （覆盖率 0.00），连续未覆盖 1 批
- `INGEST_FAULTS` 高模PBO纤维 (`PBO_HM`): 覆盖 3/3 （覆盖率 1.00），连续未覆盖 0 批

## 未覆盖层级归因（末端清单）

- [MAIN] 沥青基碳纤维 (`CARBON_PITCH`) 连续 2 批未覆盖，最高初检分 0.732745 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「沥青基碳纤维」(CARBON_PITCH) 最高初检分 0.7327 已达门槛 0.60，但连续 2 批未曝光，窗口内 2 批探索预算耗尽（MAIN-B05, MAIN-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [MAIN] 中碱C玻璃纤维 (`GLASS_C`) 连续 2 批未覆盖，最高初检分 0.470622 -> `LOW_SCORE_BELOW_GATE`；建议动作 `SUPPLEMENT_ANNOTATION`
  - 层级「中碱C玻璃纤维」(GLASS_C) 共 3 个候选，最高初检分 0.4706 低于进入门槛 0.60；建议补充人工标注、复核该层级构造相似度向量与同义词归一，或评估下调门槛/增设定向查询意图后再安排曝光。
- [TIGHT] PAN基高强碳纤维 (`CARBON_PAN_HS`) 连续 4 批未覆盖，最高初检分 0.782671 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「PAN基高强碳纤维」(CARBON_PAN_HS) 最高初检分 0.7827 已达门槛 0.60，但连续 4 批未曝光，窗口内 4 批探索预算耗尽（TIGHT-B03, TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] PAN基高模碳纤维 (`CARBON_PAN_HM`) 连续 2 批未覆盖，最高初检分 0.758729 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「PAN基高模碳纤维」(CARBON_PAN_HM) 最高初检分 0.7587 已达门槛 0.60，但连续 2 批未曝光，窗口内 2 批探索预算耗尽（TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] PAN基大丝束碳纤维 (`CARBON_PAN_LT`) 连续 6 批未覆盖，最高初检分 0.69064 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「PAN基大丝束碳纤维」(CARBON_PAN_LT) 最高初检分 0.6906 已达门槛 0.60，但连续 6 批未曝光，窗口内 6 批探索预算耗尽（TIGHT-B01, TIGHT-B02, TIGHT-B03, TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 芳纶纤维 (`ARAMID`) 连续 3 批未覆盖，最高初检分 0.763772 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「芳纶纤维」(ARAMID) 最高初检分 0.7638 已达门槛 0.60，但连续 3 批未曝光，窗口内 3 批探索预算耗尽（TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 对位芳纶 (`ARAMID_PARA`) 连续 3 批未覆盖，最高初检分 0.763772 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「对位芳纶」(ARAMID_PARA) 最高初检分 0.7638 已达门槛 0.60，但连续 3 批未曝光，窗口内 3 批探索预算耗尽（TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 间位芳纶 (`ARAMID_META`) 连续 6 批未覆盖，最高初检分 0.618318 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「间位芳纶」(ARAMID_META) 最高初检分 0.6183 已达门槛 0.60，但连续 6 批未曝光，窗口内 6 批探索预算耗尽（TIGHT-B01, TIGHT-B02, TIGHT-B03, TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 玄武岩纤维 (`BASALT`) 连续 6 批未覆盖，最高初检分 0.630233 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「玄武岩纤维」(BASALT) 最高初检分 0.6302 已达门槛 0.60，但连续 6 批未曝光，窗口内 6 批探索预算耗尽（TIGHT-B01, TIGHT-B02, TIGHT-B03, TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 连续玄武岩纤维 (`BASALT_CONT`) 连续 6 批未覆盖，最高初检分 0.630233 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「连续玄武岩纤维」(BASALT_CONT) 最高初检分 0.6302 已达门槛 0.60，但连续 6 批未曝光，窗口内 6 批探索预算耗尽（TIGHT-B01, TIGHT-B02, TIGHT-B03, TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 玄武岩短切纤维 (`BASALT_CHOP`) 连续 6 批未覆盖，最高初检分 0.588352 -> `LOW_SCORE_BELOW_GATE`；建议动作 `SUPPLEMENT_ANNOTATION`
  - 层级「玄武岩短切纤维」(BASALT_CHOP) 共 3 个候选，最高初检分 0.5884 低于进入门槛 0.60；建议补充人工标注、复核该层级构造相似度向量与同义词归一，或评估下调门槛/增设定向查询意图后再安排曝光。
- [TIGHT] 玻璃纤维 (`GLASS`) 连续 6 批未覆盖，最高初检分 0.663507 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「玻璃纤维」(GLASS) 最高初检分 0.6635 已达门槛 0.60，但连续 6 批未曝光，窗口内 6 批探索预算耗尽（TIGHT-B01, TIGHT-B02, TIGHT-B03, TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 无碱E玻璃纤维 (`GLASS_E`) 连续 6 批未覆盖，最高初检分 0.573791 -> `LOW_SCORE_BELOW_GATE`；建议动作 `SUPPLEMENT_ANNOTATION`
  - 层级「无碱E玻璃纤维」(GLASS_E) 共 6 个候选，最高初检分 0.5738 低于进入门槛 0.60；建议补充人工标注、复核该层级构造相似度向量与同义词归一，或评估下调门槛/增设定向查询意图后再安排曝光。
- [TIGHT] 高强S玻璃纤维 (`GLASS_S`) 连续 6 批未覆盖，最高初检分 0.663507 -> `BUDGET_EXHAUSTED`；建议动作 `ADD_BUDGET`
  - 层级「高强S玻璃纤维」(GLASS_S) 最高初检分 0.6635 已达门槛 0.60，但连续 6 批未曝光，窗口内 6 批探索预算耗尽（TIGHT-B01, TIGHT-B02, TIGHT-B03, TIGHT-B04, TIGHT-B05, TIGHT-B06）；建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。
- [TIGHT] 中碱C玻璃纤维 (`GLASS_C`) 连续 6 批未覆盖，最高初检分 0.470622 -> `LOW_SCORE_BELOW_GATE`；建议动作 `SUPPLEMENT_ANNOTATION`
  - 层级「中碱C玻璃纤维」(GLASS_C) 共 3 个候选，最高初检分 0.4706 低于进入门槛 0.60；建议补充人工标注、复核该层级构造相似度向量与同义词归一，或评估下调门槛/增设定向查询意图后再安排曝光。

## 对照：纯初检分基线 vs UCB+覆盖缺口

- CARBON_PAN_HS: 基线覆盖 7 个材料 / 新策略覆盖 8 个材料
- CARBON_PAN_HM: 基线覆盖 2 个材料 / 新策略覆盖 4 个材料
- CARBON_PAN_LT: 基线覆盖 0 个材料 / 新策略覆盖 4 个材料
- CARBON_PITCH: 基线覆盖 0 个材料 / 新策略覆盖 3 个材料
- ARAMID_PARA: 基线覆盖 4 个材料 / 新策略覆盖 6 个材料
- ARAMID_META: 基线覆盖 0 个材料 / 新策略覆盖 3 个材料
- BASALT_CONT: 基线覆盖 0 个材料 / 新策略覆盖 4 个材料
- BASALT_CHOP: 基线覆盖 0 个材料 / 新策略覆盖 3 个材料
- UHMWPE_HM: 基线覆盖 0 个材料 / 新策略覆盖 5 个材料
- GLASS_E: 基线覆盖 0 个材料 / 新策略覆盖 5 个材料
- GLASS_S: 基线覆盖 0 个材料 / 新策略覆盖 3 个材料
- GLASS_C: 基线覆盖 0 个材料 / 新策略覆盖 2 个材料
- PBO_HM: 基线覆盖 3 个材料 / 新策略覆盖 3 个材料
