# 古建彩绘修复评审报告

## 输入与参数

- 样本种子：`20260517`
- 图层尺寸：`160 × 112`
- 参数快照标识：`bd36873481990e9c0e51`
- 快照状态：`committed / quantization_complete`
- 量化级数：`7`
- 损伤强调系数：`1.45`
- 目标色域：`{'l_min': 18.0, 'l_max': 91.0, 'chroma_max': 42.0}`
- 色相偏移上限：`0.5°`
- 可辨识度指标：`0.115628503`

## 区域类别统计

| class | 中文名 | pixels |
|---|---:|---:|
| lossless | 无损 | 13383 |
| blistering | 起甲 | 1442 |
| peeling | 剥落 | 1285 |
| hollowing | 空鼓 | 1810 |

## 损伤量化级归属

| level | pixels |
|---:|---:|
| 0 | 0 |
| 1 | 2 |
| 2 | 1288 |
| 3 | 880 |
| 4 | 315 |
| 5 | 987 |
| 6 | 1065 |

量化边界判定逐像素记录见 `quantization/boundary_decision_records.csv`。

## 无损区色相偏移

| shift bin (deg) | pixels |
|---|---:|
| 0_to_0.125 | 11600 |
| 0.125_to_0.25 | 654 |
| 0.25_to_0.375 | 546 |
| 0.375_to_0.5 | 352 |
| over_limit | 231 |

- 色域外无损像素：`2624`
- 超限像素：`231`
- 均值偏移：`0.046832°`
- P95 偏移：`0.355908°`
- 最大偏移：`0.755786°`

超限像素及原色相角完整清单见 `gamut/hue_violations.json` 与 `gamut/hue_violations.csv`。

## 损伤可辨识度

- 小窗口：`5 × 5`
- 局部对比度定义：`CIELAB L* max-minus-min in an odd local window`
- 量化前损伤均值：`14.091483986`
- 量化后损伤均值：`11.562850299`
- 均值增益：`-2.528633687`
- 指标定义：`mean(damage-pixel local contrast after quantization) / 100`
- 低对比度阈值：`8.0`
- 低对比度像素数：`2212`
- 低对比度区域数：`17`

低对比度区域与坐标完整清单见 `contrast/low_contrast_regions.json` 与 `contrast/low_contrast_points.csv`。

## 增量重算对照

| scenario | changed mask pixels | recomputed pixels | diff pixels | all arrays equal |
|---|---:|---:|---:|---|
| mask_change | 64 | 144 | 0 | True |
| emphasis_change | 0 | 6609 | 0 | True |

逐像素差异索引与数组哈希见各场景的 `diff_index.json`；全量重算数组位于 `full_recompute/`。

## 生成真值核对

| check | pass |
|---|---|
| region_truth_category_aligned | True |
| quantization_levels_equal_truth | True |
| outside_gamut_equal_truth | True |
| hue_violations_equal_truth | True |
| contrast_metric_equal_truth | True |
| contrast_after_equal_truth | True |

## 诊断视图

打开 `diagnostics/diagnostic_view.html` 查看融合、量化色阶、色域映射、局部对比度与低对比度标记的并列视图。
