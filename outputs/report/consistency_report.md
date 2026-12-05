# 手语数学课时空间声像与遮挡诊断一致性报告

- 固定种子：`20261206`
- 帧规格：`160x120@25fps`，共 `200` 帧 / `8.00s`
- 音频：`44100Hz` 4 声道 16-bit PCM，声道布局 `FL/FR/RL/RR`，扬声器方位 `[-45.0, 45.0, -135.0, 135.0]`
- 验收结论：**PASS**（8/8 项通过）
- 字节级复现：`True`（内存帧/真值/轨迹相等：True）

## 1. 声源对象

| 对象 | 词汇 | 手势帧区间 | 有效时间(s) | 提取并集框 | 口播事件 |
| --- | --- | --- | --- | --- | --- |
| `src_S0` | 一 | 10-45 | 0.50-1.13 | [25, 39, 25, 47] | E00@0.50s |
| `src_S1` | 加 | 50-85 | 2.12-2.70 | [104, 33, 33, 51] | E01@2.12s |
| `src_S2` | 二 | 90-125 | 3.70-4.33 | [61, 21, 34, 51] | E02@3.70s |
| `src_S3` | 等于 | 130-165 | 5.28-6.02 | [71, 86, 28, 34] | E03@5.28s, E04@5.60s |
| `src_S4` | 三 | 170-195 | 6.90-7.48 | [116, 79, 25, 41] | E05@6.90s |

## 2. 声像跳变时刻

| 帧 | 时间(s) | 从 | 到 | 方位从(°) | 方位到(°) | 跳变量(°) | 显著跳变 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 54 | 2.16 | src_S0(一) | src_S1(加) | -63.43 | 60.74 | 124.17 | 是 |
| 93 | 3.72 | src_S1(加) | src_S2(二) | 63.96 | 8.07 | 55.89 | 是 |
| 133 | 5.32 | src_S2(二) | src_S3(等于) | -3.81 | -44.93 | 41.11 | 是 |
| 173 | 6.92 | src_S3(等于) | src_S4(三) | -42.76 | 61.71 | 104.48 | 是 |

## 3. 方位能量分箱（前 6 箱）

| 方位区间(°) | 能量占比 | 命中帧次 |
| --- | --- | --- |
| [60.0, 75.0) | 0.3559 | 26 |
| [-60.0, -45.0) | 0.2972 | 21 |
| [0.0, 15.0) | 0.1405 | 11 |
| [-75.0, -60.0) | 0.1246 | 11 |
| [-15.0, 0.0) | 0.0470 | 5 |
| [-45.0, -30.0) | 0.0175 | 2 |

## 4. 字幕安全区遮挡标记

| 标记 | 声源对象 | 词汇 | 帧区间 | 帧数 | 最大重叠比 | 建议动作 | 关联焦点 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | `src_S3` | 等于 | 130-164 | 35 | 62.07% | `move_subtitle_safe_area` | src_S3 |
| 1 | `src_S4` | 三 | 170-194 | 25 | 48.65% | `move_subtitle_safe_area` | src_S4 |

## 5. 局部重算一致性

- 口播时刻平移：受影响帧 30/200，最大增益差 `0.000e+00`，容差 `1e-09`，结论：**一致**。
- 头部朝向偏移：受影响帧 51/200，最大增益差 `0.000e+00`，容差 `1e-09`，结论：**一致**。

## 6. 解析核对与守恒越界

- 方位旋转解析核对：165 组，最大角度差 `1.066e-14°`。
- 能量守恒核对：1000 项，VBAP 平方和最大误差 `3.331e-16`，增益能量最大相对误差 `2.220e-16`。
- 越界时刻清单：**空**（全部时刻满足能量守恒容差）。
- 方位越界项：**空**。

## 7. 验收明细

| 检查项 | 结果 |
| --- | --- |
| determinism_byte_identical | PASS |
| extraction_matches_manual_gt | PASS |
| analytical_azimuth_formula | PASS |
| rotation_convention_unit_cases | PASS |
| occlusion_marks_consistent_with_gt | PASS |
| local_recompute_matches_full | PASS |
| energy_conservation_and_bounds | PASS |
| multichannel_integer_pcm_valid | PASS |

## 8. 复算方式

```bash
uv venv --python 3.10 .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/generate_samples.py --seed 20261206 --out outputs/sample
.venv/bin/python scripts/render_audio.py --sample outputs/sample --out outputs
.venv/bin/python run_pipeline.py
.venv/bin/python tests/test_acceptance.py
```
