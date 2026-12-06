# 多测点工地声环境规律性调查报告

## 1. 装载与录音清单

- 装载错误/警告：0 条；错误级别问题：0 条。
- 已装载测点录音：6 个；采样率/通道配置在 `loading/recording_inventory.csv` 中逐项列出。

## 2. 频谱阶梯分类

- 逐帧能量加权质心、低/中/高频能量比重与迟滞防抖标签见 `features/frame_features.csv`。
- 类别切换候选见 `classification/category_switches.csv`；稳定序列使用中位数平滑、边界迟滞和最短保持帧数。
- 全测点稳定类别帧计数：`HIGH_HISS`=8025, `LOW_RUMBLE`=38765, `MECHANICAL_DRONE`=10738

## 3. 节拍周期诊断

- 选定共享拍间隔：`0.6` s；候选周期、折算拍数、片内相位一致度和竞争得分见 `rhythm/diagnostic_periods.csv`。
- 拍间隔分布：n=108，中位数=0.6 s，P10=0.574747 s，P90=0.629602 s，MAD=0.015 s。

| candidate_id | cycle_period_s | beat_period_s | phase_consistency_mean | interval_alignment_support | score | selected |
| --- | --- | --- | --- | --- | --- | --- |
| METER-SELECTED | 2.4 | 0.6 | 0.714044 | 1.0 | 0.74846 | True |
| SELECTED | 2.002858 | 0.4 | 0.0 | 0.817857 | 0.284521 | False |
| C71 | 2.025456 | 0.506364 | 0.0 | 0.821429 | 0.281754 | False |
| C99 | 1.822858 | 0.455715 | 0.0 | 0.853571 | 0.281311 | False |
| C56 | 1.2 | 0.4 | 0.0 | 0.817857 | 0.281071 | False |
| C72 | 2.025456 | 0.405091 | 0.0 | 0.828571 | 0.27849 | False |
| C77 | 2.336 | 0.4672 | 0.0 | 0.871429 | 0.278332 | False |
| C88 | 1.42 | 0.473333 | 0.0 | 0.871429 | 0.278325 | False |

## 4. 共享节拍网格与测点平移

- 共享拍间隔 `0.6` s，每小节 `4` 拍，小节周期 `2.4` s。
- 网格总体 RMS 残差：`0.040189` s；逐测点平移与残差见 `grid/station_grid.csv`。

| station_id | grid_shift_s | relative_shift_s | rms_residual_s | max_abs_residual_s | quality | n_markers |
| --- | --- | --- | --- | --- | --- | --- |
| S01 | 0.059 | -0.025 | 0.0419 | 0.095 | good | 44 |
| S02 | 0.059 | -0.025 | 0.041059 | 0.075 | good | 44 |
| S03 | 0.059 | -0.025 | 0.042141 | 0.095 | good | 42 |
| S04 | 0.154 | 0.07 | 0.042228 | 0.1 | good | 38 |
| S05 | 0.122741 | 0.038741 | 0.035734 | 0.071259 | good | 35 |
| S06 | 0.109 | 0.025 | 0.035933 | 0.085 | good | 36 |

## 5. 事件小节时间线

| event_id | start_s | end_s | bar_number | crossed_bar_numbers | dominant_category | member_station_count | bar_conflict_stations | azimuth_deg | azimuth_reliable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| EVT-001 | 1.016944 | 2.643724 | 0 | 0;1 | LOW_RUMBLE | 6 |  | 61.705 | True |
| EVT-002 | 4.015 | 5.5175 | 2 | 1;2 | LOW_RUMBLE | 6 | S01;S04;S06 | 236.225 | True |
| EVT-003 | 6.845 | 8.4675 | 3 | 2;3 | LOW_RUMBLE | 6 |  | 61.704 | True |
| EVT-004 | 9.565 | 11.570519 | 4 | 3;4 | HIGH_HISS | 6 |  | 38.684 | True |
| EVT-005 | 11.9525 | 13.990949 | 5 | 4;5 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-006 | 14.413362 | 17.30451 | 6 | 6;7 | LOW_RUMBLE | 6 |  | 38.684 | True |
| EVT-007 | 19.1725 | 21.17244 | 8 | 7;8 | HIGH_HISS | 6 |  | 38.684 | True |
| EVT-008 | 21.5525 | 23.585 | 9 | 8;9 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-009 | 24.033144 | 26.863129 | 10 | 10;11 | LOW_RUMBLE | 6 |  | 38.684 | True |
| EVT-010 | 28.7625 | 30.772143 | 12 | 11;12 | HIGH_HISS | 6 |  | 38.684 | True |
| EVT-011 | 31.145629 | 33.189636 | 13 | 12;13 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-012 | 33.65 | 36.473832 | 14 | 14;15 | LOW_RUMBLE | 6 |  | 38.684 | True |
| EVT-013 | 38.37813 | 40.367522 | 16 | 15;16 | HIGH_HISS | 6 |  | 38.684 | True |
| EVT-014 | 40.748129 | 42.79 | 17 | 16;17 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-015 | 43.238129 | 46.095878 | 18 | 18;19 | LOW_RUMBLE | 6 |  | 38.684 | True |
| EVT-016 | 47.973129 | 49.96662 | 20 | 19;20 | HIGH_HISS | 6 |  | 38.684 | True |
| EVT-017 | 50.34313 | 52.395 | 21 | 20;21 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-018 | 52.838611 | 55.663129 | 22 | 22;23 | LOW_RUMBLE | 6 |  | 38.684 | True |
| EVT-019 | 57.568129 | 59.570172 | 24 | 23;24 | HIGH_HISS | 6 |  | 38.684 | True |
| EVT-020 | 59.9525 | 61.990104 | 25 | 24;25 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-021 | 62.44813 | 65.315 | 26 | 26;27 | LOW_RUMBLE | 6 |  | 38.684 | True |
| EVT-022 | 66.005715 | 68.965 | 28 | 27;28 | MECHANICAL_DRONE | 3 |  | 176.209 | False |
| EVT-023 | 69.58 | 70.543372 | 29 | 28;29 | HIGH_HISS | 6 |  | 38.684 | True |
| EVT-024 | 71.9525 | 72.985 | 30 | 29;30 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-025 | 76.83 | 79.698193 | 32 | 32;33 | LOW_RUMBLE | 6 |  | 38.684 | True |
| EVT-026 | 82.805 | 83.355 | 34 | 34 | LOW_RUMBLE | 1 |  |  | False |
| EVT-027 | 85.148129 | 87.18313 | 35 | 35;36 | MECHANICAL_DRONE | 6 |  | 38.684 | True |
| EVT-028 | 88.493459 | 90.03 | 37 | 36;37 | LOW_RUMBLE | 6 |  | 236.304 | True |
| EVT-029 | 91.12 | 92.742896 | 38 | 37;38 | LOW_RUMBLE | 6 |  | 61.704 | True |
| EVT-030 | 93.915 | 95.455 | 39 | 39 | LOW_RUMBLE | 6 |  | 236.315 | True |

完整事件、逐测点区间、小节重叠与冲突仲裁见 `events/event_timeline.json` 和 `events/bar_assignments.csv`。

## 6. 方位与可靠性

- 共计算 227 条相邻测点 GCC-PHAT 配对；28/30 个事件方位标记可靠。
- 低信噪比事件：EVT-026。
- 周期时延模糊事件：EVT-022。
- 配对时延、SNR、峰比、模糊间隔与 TDOA 定位残差见 `localization/tdoa_pairs.csv`。

## 7. 小节汇总与规律性判定

- 有事件小节数：40；逐小节类别、方位 circular mean 与质心均值见 `summary/bar_summary.csv`。

| source_group_id | label | regularity_score | event_count | distinct_bars | bar_quantization_ratio | normalized_interval_cv | phase_consistency_mean | grid_residual_rms_s | azimuth |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SRC-003 | regular_construction | 0.8809 | 22 | 22 | 1.0 | 0.0216 | 0.714 | 0.040189 | 38.682 |
| SRC-001 | sporadic_noise | 0.5497 | 3 | 3 | 0.3333 | 0.0162 | 0.714 | 0.040189 | 61.704 |
| SRC-004 | sporadic_noise | 0.5176 | 1 | 1 | 1.0 | 1.0 | 0.714 | 0.040189 | 176.21 |
| SRC-002 | sporadic_noise | 0.4935 | 3 | 3 | 0.0 | 0.0027 | 0.714 | 0.040189 | 236.307 |
| SRC-005 | sporadic_noise | 0.4476 | 1 | 1 | 1.0 | 1.0 | 0.714 | 0.040189 |  |

### 规律性声源清单与依据
- **REGULAR_SRC-003**：评分 0.8809，判定 `regular_construction`。
  - 事件数 22，覆盖小节 22 个：[4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18]...
  - 候选节拍片内相位一致度 0.714，网格 RMS 残差 0.040s
  - 事件起点拍网格量化率 100.00%，归一化起拍间隔 CV=0.022
  - 类别分布 {'HIGH_HISS': 7, 'MECHANICAL_DRONE': 8, 'LOW_RUMBLE': 7}，施工音色占比 68.18%
  - 可靠方位事件 22/22，方位均值 38.684°
  - 评分 0.881，阈值 0.72

## 8. 真值验收

- 总体结论：PASS。

| check_id | name | passed | detail |
| --- | --- | --- | --- |
| GEN_BYTE_REPRO | 固定种子重生成逐字节一致 | True |  |
| TIMELINE_FIELD_REPRO | 固定数据重跑时间线逐字段一致 | True |  |
| CATEGORY_ACCURACY | 主导类别阶梯帧判定准确率 | True | {"S01": 0.974969, "S02": 0.958073, "S03": 0.976429, "S04": 0.984043, "S05": 0.986233, "S06": 0.985711} |
| BEAT_PERIOD | 节拍周期诊断与真值一致 | True |  |
| GRID_SHIFT | 共享拍间隔下逐测点平移量核对 | True |  |
| EVENT_MATCH | 真值事件匹配与时间线完整性 | True | {"bar_errors": []} |
| BAR_ASSIGNMENT | 事件小节编号与真值一致 | True | [] |
| AZIMUTH_LOCALIZATION | 可靠事件方位误差与不可靠标记 | True | [{"truth_event_id": "TRUTH-C006", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C012", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C015", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C003", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C018", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C009", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C007", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-T007", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.006, "reasons": []}, {"truth_event_id": "TRUTH-C005", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C014", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C016", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C021", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-T008", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.005, "reasons": []}, {"truth_event_id": "TRUTH-T009", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.005, "reasons": []}, {"truth_event_id": "TRUTH-B001", "expected_reliable": false, "actual_reliable": false, "azimuth_error_deg": 0.023, "reasons": ["周期声导致时延峰模糊"]}, {"truth_event_id": "TRUTH-T010", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.005, "reasons": []}, {"truth_event_id": "TRUTH-C011", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C013", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C002", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C004", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-T001", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.085, "reasons": []}, {"truth_event_id": "TRUTH-T005", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.006, "reasons": []}, {"truth_event_id": "TRUTH-C008", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C001", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C020", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C017", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C010", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C019", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-C022", "expected_reliable": true, "actual_reliable": true, "azimuth_error_deg": 0.024, "reasons": []}, {"truth_event_id": "TRUTH-L001", "expected_reliable": false, "actual_reliable": false, "azimuth_error_deg": null, "reasons": ["可靠TDOA配对不足(0/0)", "低信噪比", "TDOA定位残差过大", "无法解算声源坐标"]}] |
| REGULARITY_DECISION | 规律性施工声源判定及依据 | True |  |

## 复现命令

```bash
python3 main.py all
# 或分步：
python3 -m acoustic_survey.cli generate --config config/survey_config.json --output data
python3 -m acoustic_survey.cli run --config config/survey_config.json --data data --output outputs
python3 -m acoustic_survey.cli verify --config config/survey_config.json --data data --output outputs
```
