# 候选裁定验收报告

- 生成时间(UTC): 2026-12-06T19:34:50+00:00
- 裁定配置版本: `analysis-config-v1.0.0`
- 总体结论: **PASS — 全部验收检查通过**

## 逐片段真值核对

- 真值事件 7/7 匹配；切分片段 7 个
- 边界命中 7（命中率 100.00%）
- 二分标签正确 7/7（准确率 100.00%）
- 天体类 P/R/F1 = 1.0/1.0/1.0；干扰类 P/R/F1 = 1.0/1.0/1.0
- 混淆矩阵(行=真值, 列=预测): {'astro': {'pred_astro': 3, 'pred_rfi': 0}, 'rfi': {'pred_astro': 0, 'pred_rfi': 4}}

| 真值事件 | 情形 | 真值标签 | 匹配片段 | 片段帧范围 | 帧误差(起/止) | 时间IoU | 边界命中 | 预测标签 | 可信度 | 矛盾 |
|---|---|---|---|---|---|---:|---|---|---:|---|
| `EVT-ADJ-ASTRO-01` | weak_astro_adjacent_strong_rfi | astro | `SEG-971B2F1FFF69` | 130–161 | 4/5 | 0.780 | 是 | astro | 0.959 |  |
| `EVT-ADJ-RFI-01` | weak_astro_adjacent_strong_rfi | rfi | `SEG-B40399D54349` | 109–149 | 1/1 | 0.953 | 是 | rfi | 0.960 | ⚠ |
| `EVT-ASTRO-STD-01` | standard_wide_astro | astro | `SEG-6A5D402AB96C` | 273–295 | 3/3 | 0.793 | 是 | astro | 0.957 | ⚠ |
| `EVT-POINT-DEV-01` | pointing_deviation | rfi | `SEG-56C4746C1225` | 53–85 | 3/3 | 0.846 | 是 | rfi | 0.600 | ⚠ |
| `EVT-RFI-BB-01` | broadband_impulse | rfi | `SEG-D5B4CF79D36E` | 180–189 | 2/5 | 0.588 | 是 | rfi | 0.951 | ⚠ |
| `EVT-RFI-PER-01` | periodic_switching | rfi | `SEG-C90D1CBBD10B` | 280–322 | 0/0 | 1.000 | 是 | rfi | 0.906 | ⚠ |
| `EVT-SCINT-01` | short_scintillation | astro | `SEG-DB13191198BC` | 204–226 | 2/2 | 0.852 | 是 | astro | 0.942 | ⚠ |

## 验收检查项

| 检查ID | 检查内容 | 结果 | 证据 |
|---|---|:--:|---|
| `GEN-DETERMINISM` | 固定种子生成可复现且覆盖三类必需情形 | ✅ PASS | 两次渲染数组完全一致=True；覆盖情形=['broadband_impulse', 'periodic_switching', 'pointing_deviation', 'short_scintillation', 'standard_wide_astro', 'weak_astro_adjacent_strong_rfi'] |
| `MATCH-ALL` | 全部真值事件均匹配到切分片段 | ✅ PASS | 真值 7 个，匹配 7 个；未匹配真值=[]；多余片段=[] |
| `BOUNDARY-HIT` | 切分边界命中率达到验收门限(>=85%) | ✅ PASS | 边界命中 7/7，命中率 100.00%；判据 IoU>=0.55、帧误差<=8 |
| `LABEL-CONFUSION` | 二分标签与真值一致(准确率>=90%) | ✅ PASS | 标签准确率 100.00%；混淆矩阵={'astro': {'pred_astro': 3, 'pred_rfi': 0}, 'rfi': {'pred_astro': 0, 'pred_rfi': 4}} |
| `CASE-ADJACENT` | 弱天体紧邻强干扰：双片段分离且裁定正确 | ✅ PASS | 弱天体 -> `SEG-971B2F1FFF69` 帧130-161 通道53-59 label=astro conf=0.959 边界帧误差(4,5) IoU=0.78；强干扰 -> `SEG-B40399D54349` 帧109-149 通道44-48 label=rfi conf=0.960 边界帧误差(1,1) IoU=0.95；频带不重叠=True |
| `CASE-SCINT` | 短时闪烁：边界命中、天体标签与周期特征 | ✅ PASS | -> `SEG-DB13191198BC` label=astro conf=0.942 periods=3 boundary_hit=True IoU=0.85 |
| `CASE-POINTING` | 指向偏离：形态-指向矛盾被标记且按规则保守裁定 | ✅ PASS | -> `SEG-56C4746C1225` label=rfi conf=0.600(矛盾封顶0.6)；矛盾类型=['astro_morphology_pointing_mismatch', 'astro_rfi_morphology_ambiguous']；未消解=True；指向角距={'SRC_A': 91.147, 'SRC_B': 7.499}；IoU=0.85 |
| `REVIEW-ORDER` | 复核清单按可信度降序排列 | ✅ PASS | 可信度序列=[0.96, 0.959, 0.957, 0.951, 0.942, 0.906, 0.6] |
| `EVIDENCE-TRACE` | 证据条目完整且标注特征分量/阈值/配置版本 | ✅ PASS | 7 个片段共 93 条证据，全部引用 analysis-config-v1.0.0 |
| `ARTIFACTS` | 片段目录与全部判定产物落盘 | ✅ PASS | 必备文件齐全=True；逐片段 JSON 齐全=True；目录=/home/liang/feedback/uid42a8691e-default-1051/output/batch_night_001 |
| `HISTORY-REUSE` | 片段标识稳定且历史确认可跨批次沿用 | ✅ PASS | 同批次重跑按 segment_id 沿用（verdict_source=history_confirmed）；第二批复现片段 `SEG-C465EAD5EE5E`（中心 1285.9 MHz）经复现键/容差匹配继承自 `SEG-B40399D54349`（确认片段 `SEG-B40399D54349`，中心 1286.1 MHz），label=rfi，from_history=True |
| `SCAN-GRID` | 门限扫描网格完整且默认参数点可评估 | ✅ PASS | 网格点 45 个；默认点 score=1.0，边界命中率=1.0，标签准确率=1.0；最佳点 k=3.8 score=1.0 |

## 门限扫描摘要

- 网格点 45 个，完整结果见 `output/scan/scan_report.md` 与 `scan_results.csv`
- 默认参数点 (k_core=4.5, merge_gap=6, min_run=3): 边界命中率 1.0，标签准确率 1.0，综合分 1.0
- 网格最佳点: k_core=3.8, merge_gap=3, min_run=2，综合分 1.0

## 复核结论与下一步

- `output/batch_night_001/review_list.md` 为按可信度降序的复核清单，矛盾片段带类别标记；
- 弱天体紧邻强干扰对已被拆为两个独立片段并分别裁定，可按清单决定高分辨率复核顺序；
- 指向偏离片段按规则标记为未消解形态-指向矛盾并以保守可信度进入复核；
- 历史确认演示证明片段标识稳定、跨批次可沿用已确认结论。
