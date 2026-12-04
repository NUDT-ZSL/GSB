# 种质展厅空间音频流水线 · 运行摘要

- 路线：`hall_tour_main`，固定种子 `20261205`
- 样本目录：`/home/liang/feedback/uid42a8691e-default-948/samples/seed_hall`
- 标本声源对象：36 件；声道数：6；帧数：1470（dt=0.1s）
- 分区：Z1 禾谷类展区, Z2 豆科展区, Z3 油料经济作物展区

## 关键结果

- 能量守恒最大相对误差（归一后）：`6.144e-16`，容差 `1e-06`
- 回放 vs 实时渲染：**一致**；最大角度差 `0.000e+00°`，最大增益差 `0.000e+00`
- 首个不一致时刻：`无`
- 焦点切换事件：35；声像跳变簇：48
- 分区边界跨越突变：2 处（检出突变 2 处）
- 讲解-听感不一致段落：**21 / 36**

## 受干扰段落

| 时间段(s) | 讲解标本 | 分区 | 听感焦点 | 能量比(讲解/焦点) |
| --- | --- | --- | --- | --- |
| 0.0-2.5 | S001 | Z1 | S004 | 0.443 |
| 2.5-5.2 | S002 | Z1 | S004 | 0.451 |
| 5.2-8.9 | S003 | Z1 | S004 | 0.144 |
| 11.6-15.3 | S005 | Z1 | S006 | 0.323 |
| 18.0-21.7 | S007 | Z1 | S008 | 0.813 |
| 28.1-30.8 | S010 | Z1 | S009 | 0.342 |
| 34.5-37.2 | S012 | Z1 | S011 | 0.051 |
| 41.7-44.4 | S014 | Z2 | S013 | 0.255 |
| 48.1-50.8 | S016 | Z2 | S015 | 0.231 |
| 50.8-54.5 | S017 | Z2 | S018 | 0.035 |
| 57.2-60.9 | S019 | Z2 | S020 | 0.196 |
| 67.3-70.0 | S022 | Z2 | S021 | 0.073 |
| 73.7-76.4 | S024 | Z2 | S023 | 0.337 |
| 76.4-80.9 | S025 | Z3 | S026 | 0.260 |
| 83.6-87.3 | S027 | Z3 | S026 | 0.104 |
| 87.3-90.0 | S028 | Z3 | S026 | 0.098 |
| 93.7-96.4 | S030 | Z3 | S029 | 0.069 |
| 100.1-102.8 | S032 | Z3 | S031 | 0.253 |
| 102.8-106.5 | S033 | Z3 | S031 | 0.246 |
| 106.5-109.2 | S034 | Z3 | S031 | 0.891 |
| 109.2-112.9 | S035 | Z3 | S036 | 0.534 |

## 验收

- 总判定：**PASS**
  - [PASS] cardinal_azimuth_unit_cases: 正前/左/右/上及偏航90°的解析方位用例全部符合手算值
  - [PASS] analytic_azimuth_formula_crosscheck: 独立旋转矩阵公式与流水线逐帧方位角最大偏差 az=2.842e-14° el=5.329e-15°，容差 1e-07°
  - [PASS] vbap_vector_basis_law: VBAP 增益能量 Σg²=1（最大偏差 2.22e-16），扬声器方向单点定位、相邻对等分正确，声道数≥4
  - [PASS] multichannel_energy_conservation: 归一后能量相对误差 max=6.144e-16（容差 1e-06）；VBAP 方向能量误差 4.44e-16；分箱重构相对误差 3.29e-19
  - [PASS] replay_vs_realtime_consistency: 实时渲染与重新加载样本的回放逐帧比对：一致；最大角度差 0.00e+00°，最大增益差 0.00e+00；首个不一致时刻 None；快照 v001 按版本复现校验=通过
  - [PASS] replay_mismatch_detector_selftest: 注入增益扰动于帧 57 -> 检出首不一致帧 57；注入角度扰动于帧 83 -> 检出帧 83
  - [PASS] focus_jump_localized_to_specimen: 35/35 个焦点切换均带具体标本定位与时刻；分区突变 2 处；问题 0 个
  - [PASS] output_artifacts_present: 必需产物 15 类齐全；SVG 大小 41908 bytes
  - [PASS] diagnostic_svg_geometry: SVG 坐标全部有限且在画布内；展厅区域圆形图元 59 个（≥36 标本）；异常坐标 0 个
  - [PASS] deterministic_generator_reproducibility: 同固定种子两次生成逐字节一致（不一致文件 0），与仓库样本目录漂移文件 0；生成 36 标本 / 1470 帧
  - [PASS] snapshot_versioning_and_immutability: 快照按 v001/v002 整体写入；写 v002 后 v001 哈希不变；按版本可复现数组；重复写同版本被拒绝

## 产物

- `source_objects.json`：每个标本的映射参数、有效时间区间、分区、网格特征
- `azimuth_elevation.csv`：逐帧逐标本头坐标系方位角/仰角/距离
- `gain_curves.csv` / `gain_before_after.csv` / `gain_normalization_records.csv`：多声道增益与归一前后对照
- `energy_bins.csv`：水平方位分箱能量
- `focus_switch_report.json` / `focus_consistency.csv`：焦点切换与一致性报告
- `replay_comparison.json` / `replay_frame_diff.csv`：回放比对
- `diagnostic_view.svg` / `diagnostic_view.png`：诊断视图
- 快照：`/home/liang/feedback/uid42a8691e-default-948/snapshots/hall_tour_main` 版本目录
