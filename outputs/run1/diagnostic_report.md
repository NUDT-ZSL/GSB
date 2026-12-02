# 含烟尘疏散通道应急照明可达照度 · 诊断报告

- 内核版本：`smoke_egress 1.0.0`（仅依赖 NumPy + 标准库，离线运行）
- 固定种子：`20261203`；场景 schema：`smoke-egress-scene/v1`
- 浓度场版本：`smoke-v1-0a13cad9bf`
- 光源配置版本：`lights-v1-076874fa32`
- 通道：近腿 14.0 m + 转角 + 远腿 12.0 m，宽 2.4 m，高 3.0 m，总长 26.0 m
- 求解配置：形态因子 GL 阶数 16（解析核对阶数 24），透射率 Simpson 采样 128 区间，辐射度迭代容差 1e-11，可见性阈值 1.00 lx

## 1. 场景校验与面元/光源清单

校验通过：面元 108 个；角色分布 {'floor': 18, 'ceiling': 18, 'wall': 68, 'opening': 2, 'light': 2}；视点 16 个；解析参考点 8 个；形态因子解析核对对 24 个。

面元面积预算（完整性核对）：

| 角色 | 总面积 m² |
| --- | --- |
| floor | 62.4000 |
| ceiling | 62.4000 |
| wall | 156.0000 |
| opening | 14.4000 |
| light | 0.2880 |

光源列表：

| 光源 | 名称 | 布点 | 功率 lm | 挂载面元 | 灯具面积 m² |
| --- | --- | --- | --- | --- | --- |
| L_NEAR | 近端应急灯 | near_end | 1.800e+03 | P-L-NEAR | 0.1440 |
| L_CORNER | 转角应急灯 | corner | 2.600e+03 | P-L-CORNER | 0.1440 |

## 2. 形态因子矩阵

- 矩阵规模：108×108；行和范围 [0.999946, 1.027068]，均值 1.003121，最大行和归一化偏差 2.707e-02（容差 5e-02）
- 互易性误差：最大通量误差 |A_iF_ij−A_jF_ji| = 1.041e-03；最大相对互易误差 3.663e-03（显著对 3.663e-03，容差 1e-02）
- 通道中心路径遮挡诊断：F>1e-6 的 6244 对中，中心线段落在 L 形通道体积外的 310 对（应为 0 或仅来自非可视反射方向）。

逐对形态因子解析核对：

| 核对对 | 类型 | 来源 | 解析 F | 数值 F | 绝对差 | 相对差 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FF-PAR-IN-T1-00 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 6.939e-17 | 6.559e-16 | PASS |
| FF-PAR-IN-T1-01 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 6.939e-17 | 6.559e-16 | PASS |
| FF-PAR-IN-T1-02 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 1.665e-16 | 1.574e-15 | PASS |
| FF-PAR-IN-T1-03 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 5.551e-17 | 5.247e-16 | PASS |
| FF-PAR-IN-T1-04 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 5.551e-17 | 5.247e-16 | PASS |
| FF-PAR-IN-T1-05 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 5.551e-17 | 5.247e-16 | PASS |
| FF-PAR-IN-T1-06 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 5.551e-17 | 5.247e-16 | PASS |
| FF-PAR-IN-T1-07 | parallel_opposed | in_scene | 0.1058 | 0.1058 | 5.551e-17 | 5.247e-16 | PASS |
| FF-PAR-IN-T2-00 | parallel_opposed | in_scene | 0.0461 | 0.0461 | 6.939e-18 | 1.504e-16 | PASS |
| FF-PAR-IN-T2-01 | parallel_opposed | in_scene | 0.0461 | 0.0461 | 0.0000 | 0.0000 | PASS |
| FF-PAR-IN-T2-02 | parallel_opposed | in_scene | 0.0461 | 0.0461 | 1.318e-16 | 2.858e-15 | PASS |
| FF-PAR-IN-T2-03 | parallel_opposed | in_scene | 0.0461 | 0.0461 | 1.318e-16 | 2.858e-15 | PASS |
| FF-PAR-IN-T3-00 | parallel_opposed | in_scene | 0.1168 | 0.1168 | 3.053e-16 | 2.613e-15 | PASS |
| FF-PAR-IN-T3-01 | parallel_opposed | in_scene | 0.1168 | 0.1168 | 3.053e-16 | 2.613e-15 | PASS |
| FF-PAR-IN-T3-02 | parallel_opposed | in_scene | 0.1168 | 0.1168 | 1.249e-16 | 1.069e-15 | PASS |
| FF-PAR-IN-T3-03 | parallel_opposed | in_scene | 0.1168 | 0.1168 | 1.249e-16 | 1.069e-15 | PASS |
| FF-PAR-IN-T3-04 | parallel_opposed | in_scene | 0.1168 | 0.1168 | 1.110e-16 | 9.503e-16 | PASS |
| FF-PAR-IN-T3-05 | parallel_opposed | in_scene | 0.1168 | 0.1168 | 1.665e-16 | 1.425e-15 | PASS |
| FF-PERP-IN-CORNER-B0 | perp_shared_edge | in_scene | 0.1968 | 0.1968 | 1.485e-08 | 7.549e-08 | PASS |
| FF-PERP-IN-CORNER-B1 | perp_shared_edge | in_scene | 0.1968 | 0.1968 | 1.485e-08 | 7.549e-08 | PASS |
| FF-CAN-PAR-2x2-c1 | parallel_opposed | canonical | 0.4153 | 0.4153 | 3.886e-16 | 9.358e-16 | PASS |
| FF-CAN-PAR-16x24-c3 | parallel_opposed | canonical | 0.1058 | 0.1058 | 6.939e-17 | 6.559e-16 | PASS |
| FF-CAN-PERP-1x1x1 | perp_shared_edge | canonical | 0.2000 | 0.2000 | 5.551e-17 | 2.775e-16 | PASS |
| FF-CAN-PERP-CORNER | perp_shared_edge | canonical | 0.1968 | 0.1968 | 1.485e-08 | 7.549e-08 | PASS |

解析核对合计：24/24 通过。

## 3. 无烟尘漫反射辐射度迭代

- 迭代轮数：17；收敛：是；最终更新残差 5.760e-12，方程残差 1.549e-12
- 能量平衡：发射光通量 4400.00 lm，吸收 4423.432，吸收/发射比 1.005326，相对不平衡 5.326e-03
- 基础照度 H0（无烟尘）：min 0.7474 lx / mean 31.9770 lx / max 146.0888 lx

逐轮残差轨迹（完整数据见 `radiosity_trace.json`）：

| 轮次 | 更新残差 ‖ΔB‖/‖B‖ | 方程残差 | max|B| |
| --- | --- | --- | --- |
| 1 | 3.880e-03 | 1.515e-03 | 18055.5556 |
| 2 | 1.560e-03 | 2.931e-04 | 18055.5556 |
| 3 | 3.112e-04 | 6.027e-05 | 18055.5556 |
| 4 | 6.479e-05 | 1.546e-05 | 18055.5556 |
| 5 | 1.670e-05 | 4.239e-06 | 18055.5556 |
| 6 | 4.593e-06 | 1.195e-06 | 18055.5556 |
| 7 | 1.297e-06 | 3.419e-07 | 18055.5556 |
| 8 | 3.713e-07 | 9.870e-08 | 18055.5556 |
| 9 | 1.073e-07 | 2.866e-08 | 18055.5556 |
| 10 | 3.115e-08 | 8.351e-09 | 18055.5556 |
| 11 | 9.084e-09 | 2.439e-09 | 18055.5556 |
| 12 | 2.659e-09 | 7.138e-10 | 18055.5556 |
| 13 | 7.788e-10 | 2.091e-10 | 18055.5556 |
| 14 | 2.282e-10 | 6.130e-11 | 18055.5556 |
| 15 | 6.692e-11 | 1.798e-11 | 18055.5556 |
| 16 | 1.963e-11 | 5.277e-12 | 18055.5556 |
| 17 | 5.760e-12 | 1.549e-12 | 18055.5556 |

## 4. 路径透射率积分与解析参考

### 面元间路径（6260 条）

- 主积分：composite Simpson, 128 intervals；τ 最大 7.623，T 最小 0.0005，均值 0.3339
- 与独立精确双线性网格积分参考比对：最大 |T_quad−T_ref| = 4.238e-05（容差 2e-03），平均 1.582e-06
- 采样数敏感性（梯形法，相对精确参考的最大绝对差）：

| 采样间隔数 N | 最大|T_N−T_ref| | 平均|T_N−T_ref| |
| --- | --- | --- |
| 8 | 0.0074 | 0.0009 |
| 16 | 0.0020 | 0.0002 |
| 32 | 0.0006 | 6.277e-05 |
| 64 | 0.0001 | 1.465e-05 |
| 128 | 3.189e-05 | 3.488e-06 |
| 256 | 8.761e-06 | 9.330e-07 |

### 面元→视点路径（1728 条）

- 最大 |T_quad−T_ref| = 6.055e-05；采样敏感性最大 spread = 2.425e-02

### 解析参考辐照度采样点核对

| 参考点 | 里程 s m | 解析 E lx | 面积光源数值 E lx | 绝对差 | 相对差 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| R00 | 1.5600 | 62.4674 | 62.0441 | 0.4233 | 0.0068 | PASS |
| R01 | 4.4200 | 24.1822 | 24.3016 | 0.1194 | 0.0049 | PASS |
| R02 | 8.0600 | 6.1894 | 6.2199 | 0.0305 | 0.0049 | PASS |
| R03 | 11.4400 | 31.4110 | 31.5800 | 0.1690 | 0.0054 | PASS |
| R04 | 13.5200 | 89.3598 | 88.7694 | 0.5904 | 0.0066 | PASS |
| R05 | 16.3800 | 34.9934 | 34.8811 | 0.1123 | 0.0032 | PASS |
| R06 | 20.2800 | 3.2713 | 3.2700 | 0.0013 | 0.0004 | PASS |
| R07 | 23.9200 | 0.7150 | 0.7150 | 4.829e-05 | 6.754e-05 | PASS |

参考辐照度核对：8/8 通过，最大相对差 6.776e-03（容差 6e-02）。

## 5. 含烟尘照度合成与逐视点

- 衰减方向核对（面元）：H_smoke ≤ H0 违约 0 个；最小 H_smoke/H0 = 0.0667，最大 = 0.7968
- 衰减方向核对（视点）：E_smoke ≤ E_base 违约 0 个；最小 E_smoke/E_base = 0.0113
- 视点合成次序无关性：打乱面元顺序重算最大差 0.000e+00（容差 1e-10）；逐视点 shuffled-fsum 最大差 0.000e+00

| 视点 | s m | x | y | 无烟尘 E lx | 含烟尘 E lx | T_eff | 贡献面元数 | 关联区段 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| V00 | 1.0000 | 1.0000 | 0.0000 | 76.0142 | 41.2308 | 0.5424 | 74 | visible |
| V01 | 2.6000 | 2.6000 | 0.0000 | 88.8596 | 45.2528 | 0.5093 | 74 | visible |
| V02 | 4.2000 | 4.2000 | 0.0000 | 44.8046 | 20.7661 | 0.4635 | 74 | visible |
| V03 | 5.8000 | 5.8000 | 0.0000 | 20.5924 | 9.5717 | 0.4648 | 74 | visible |
| V04 | 7.4000 | 7.4000 | 0.0000 | 14.1647 | 6.9680 | 0.4919 | 74 | visible |
| V05 | 9.0000 | 9.0000 | 0.0000 | 17.5490 | 8.8918 | 0.5067 | 74 | visible |
| V06 | 10.6000 | 10.6000 | 0.0000 | 33.9317 | 17.0407 | 0.5022 | 74 | visible |
| V07 | 12.2000 | 12.2000 | 0.0000 | 78.1991 | 38.0930 | 0.4871 | 74 | visible |
| V08 | 13.8000 | 13.8000 | 0.0000 | 136.2976 | 65.6025 | 0.4813 | 88 | visible |
| V09 | 15.4000 | 14.0000 | 1.4000 | 93.6359 | 22.9811 | 0.2454 | 72 | visible |
| V10 | 17.0000 | 14.0000 | 3.0000 | 40.1275 | 4.2872 | 0.1068 | 72 | visible |
| V11 | 18.6000 | 14.0000 | 4.6000 | 17.2315 | 0.7595 | 0.0441 | 72 | invisible |
| V12 | 20.2000 | 14.0000 | 6.2000 | 8.2539 | 0.1118 | 0.0135 | 72 | invisible |
| V13 | 21.8000 | 14.0000 | 7.8000 | 4.3327 | 0.0489 | 0.0113 | 72 | invisible |
| V14 | 23.4000 | 14.0000 | 9.4000 | 2.4204 | 0.0646 | 0.0267 | 72 | invisible |
| V15 | 25.0000 | 14.0000 | 11.0000 | 1.3786 | 0.0623 | 0.0452 | 72 | invisible |

## 6. 可见区段判定与调整建议

阈值 1.00 lx 下，共 5/15 个区段不可见：

| 区段 | 视点区间 | 里程 m | 长度 m | 无烟尘最低 E | 含烟尘最低 E | 阈值 | 差值(阈值−实测) | 最差点 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SEG-10 | V10→V11 | 17.0–18.6 | 1.6000 | 17.2315 | 0.7595 | 1.0000 | 0.2405 | V11 |
| SEG-11 | V11→V12 | 18.6–20.2 | 1.6000 | 8.2539 | 0.1118 | 1.0000 | 0.8882 | V12 |
| SEG-12 | V12→V13 | 20.2–21.8 | 1.6000 | 4.3327 | 0.0489 | 1.0000 | 0.9511 | V13 |
| SEG-13 | V13→V14 | 21.8–23.4 | 1.6000 | 2.4204 | 0.0489 | 1.0000 | 0.9511 | V13 |
| SEG-14 | V14→V15 | 23.4–25.0 | 1.6000 | 1.3786 | 0.0623 | 1.0000 | 0.9377 | V15 |

### SEG-10（V10→V11，里程 17.0–18.6 m）

- 实测最低照度 **0.759 lx**，阈值 1.00 lx，缺口 **0.241 lx**；安全目标（×1.25）1.25 lx。
- 补光建议：优先提升 `L_CORNER`（转角应急灯）功率 2600 → 4339 lm（需增加 1739 lm，响应 0.0003 lx/lm，合法上限 5000 lm：可行）。
- 排烟建议：推断有效透射率 0.0441（τ_eff=3.122）；将烟尘消光系数场整体缩放到 κ≈0.840（即降低约 16.0%）可达安全目标；排烟可行性：是。
- 综合动作：**power_boost_or_exhaust** —— 补光与排烟均可使该段达标；优先采用对演练调整更直接的补光功率方案，同时给出排烟目标作为备选。

### SEG-11（V11→V12，里程 18.6–20.2 m）

- 实测最低照度 **0.112 lx**，阈值 1.00 lx，缺口 **0.888 lx**；安全目标（×1.25）1.25 lx。
- 补光建议：优先提升 `L_CORNER`（转角应急灯）功率 2600 → 32178 lm（需增加 29578 lm，响应 0.0000 lx/lm，合法上限 5000 lm：超限）。
- 排烟建议：推断有效透射率 0.0135（τ_eff=4.301）；将烟尘消光系数场整体缩放到 κ≈0.439（即降低约 56.1%）可达安全目标；排烟可行性：是。
- 综合动作：**smoke_exhaust** —— 单灯功率提升将超过合法上限，应优先机械排烟降低该段消光系数。

### SEG-12（V12→V13，里程 20.2–21.8 m）

- 实测最低照度 **0.049 lx**，阈值 1.00 lx，缺口 **0.951 lx**；安全目标（×1.25）1.25 lx。
- 补光建议：优先提升 `L_CORNER`（转角应急灯）功率 2600 → 80199 lm（需增加 77599 lm，响应 0.0000 lx/lm，合法上限 5000 lm：超限）。
- 排烟建议：推断有效透射率 0.0113（τ_eff=4.483）；将烟尘消光系数场整体缩放到 κ≈0.277（即降低约 72.3%）可达安全目标；排烟可行性：是。
- 综合动作：**smoke_exhaust** —— 单灯功率提升将超过合法上限，应优先机械排烟降低该段消光系数。

### SEG-13（V13→V14，里程 21.8–23.4 m）

- 实测最低照度 **0.049 lx**，阈值 1.00 lx，缺口 **0.951 lx**；安全目标（×1.25）1.25 lx。
- 补光建议：优先提升 `L_CORNER`（转角应急灯）功率 2600 → 80199 lm（需增加 77599 lm，响应 0.0000 lx/lm，合法上限 5000 lm：超限）。
- 排烟建议：推断有效透射率 0.0113（τ_eff=4.483）；将烟尘消光系数场整体缩放到 κ≈0.277（即降低约 72.3%）可达安全目标；排烟可行性：是。
- 综合动作：**smoke_exhaust** —— 单灯功率提升将超过合法上限，应优先机械排烟降低该段消光系数。

### SEG-14（V14→V15，里程 23.4–25.0 m）

- 实测最低照度 **0.062 lx**，阈值 1.00 lx，缺口 **0.938 lx**；安全目标（×1.25）1.25 lx。
- 补光建议：优先提升 `L_CORNER`（转角应急灯）功率 2600 → 62855 lm（需增加 60255 lm，响应 0.0000 lx/lm，合法上限 5000 lm：超限）。
- 排烟建议：推断有效透射率 0.0452（τ_eff=3.098）；将烟尘消光系数场整体缩放到 κ≈0.032（即降低约 96.8%）可达安全目标；排烟可行性：是。
- 综合动作：**smoke_exhaust** —— 单灯功率提升将超过合法上限，应优先机械排烟降低该段消光系数。

## 7. 验收与修订一致性核对

| 验收项 | 结论 | 关键指标 |
| --- | --- | --- |
| scene_validation | PASS | patch_count=108.000; light_count=2.000; viewpoint_count=16.000 |
| form_factor_analytic | PASS | passed_count=24.000; total=24.000; max_abs_diff=1.485e-08; max_rel_diff=7.549e-08 |
| form_factor_reciprocity | PASS | max_abs_flux_error=0.001; max_rel_reciprocity_error=0.004; max_rel_over_significant=0.004; mean_abs_flux_error=6.642e-06 |
| form_factor_row_sum | PASS | min_row_sum=1.000; max_row_sum=1.027; max_abs_deviation=0.027; tolerance=0.050 |
| transmittance_reference | PASS | pair_max_abs_diff=4.238e-05; view_max_abs_diff=6.055e-05; tolerance=0.002 |
| transmittance_sensitivity | PASS | pair_finest_max_diff=8.761e-06; view_finest_max_diff=2.293e-05; tolerance=0.002 |
| reference_irradiance | PASS | passed_count=8.000; total=8.000; max_rel_diff=0.007; tolerance=0.060 |
| attenuation_direction | PASS | patch_violations=0.000; view_violations=0.000; patch_min_ratio=0.067; patch_max_ratio=0.797 |
| viewpoint_order_independence | PASS | max_abs_diff_under_patch_shuffle=0.000; trials=3.000; tolerance=1.000e-10; max_per_view_shuffled_diff=0.000 |
| deterministic_generation | PASS |  |
| business_error_codes | PASS |  |
| incremental_smoke | PASS | patch_max_abs_diff=1.421e-14; view_max_abs_diff=5.551e-17; changed_grid_cells=132.000; recomputed_patches=66.000 |
| incremental_power | PASS | old_power_lm=2.600e+03; new_power_lm=4.200e+03; patch_max_abs_diff=1.215e-08; view_max_abs_diff=4.682e-09 |
| snapshot_freshness_current | PASS |  |
| snapshot_staleness_rejected | PASS |  |

**总体验收：PASSED ✅**；报告见 `acceptance.json`。

## 附：数据文件

- `patches.csv` / `patch_list.json`：面元清单、面积、材质与发射参数
- `lights.json`：光源列表与合法功率范围
- `form_factors.npy` / `form_factor_report.json`：形态因子矩阵与核对
- `radiosity_trace.json` / `base_illuminance.csv`：辐射度迭代轨迹与基础照度
- `transmittance_pair_paths.csv` / `transmittance_view_paths.csv` / `transmittance_report.json`
- `smoke_patch_illuminance.csv`：含烟尘逐面元照度与直接/间接分解
- `viewpoint_illuminance.csv` / `viewpoint_composite.json`：逐视点照度与深度合成台账
- `visibility_segments.csv` / `visibility_segments.json` / `recommendations.json`
- `snapshot.json` / `snapshot_manifest.json`：带版本的结果快照
