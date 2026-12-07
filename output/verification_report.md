# 蜂箱巡检声学分析 · 验收与误判归因报告

- 固定种子：`20261208`；配置：帧长 256 / 帧移 64 / 采样率 8000 Hz
- 验收检查：70 项，失败 0 项
- 软诊断未过项（不影响验收结论，已进入误判归因）：3 项
- 总体结论：**PASS ✅**

## 逐样本核对

### s1_standard — 综合标准样本：固定延迟/耦合 + 双讲 + 三类归属
- 逐帧状态准确率（滞后判决）：0.9876；原始判决 0.9219；区间投影后 0.9912（共 2497 帧）
- 延迟核对：远单讲稳定帧 MAE=0.0 （精确率 1.0，n=598）；全有效帧 MAE=13.5875，精确率=0.7667（含双讲干扰帧）；越界真值帧 0，显式标记不可估 0（率 None）
- 耦合核对 EPATH-01：真值 g=0.42，中位估计 0.4198，相对误差 0.0006（598 帧）→ 通过
- 区间 TRUTH-DI-01 ↔ DI-s1_standard-01：起点Δ=-64 采样，终点Δ=128 → 通过
- 区间 TRUTH-DI-02 ↔ DI-s1_standard-02：起点Δ=-64 采样，终点Δ=128 → 通过
- 归属 TRUTH-EP-01：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s1_standard-01，置信度 0.979）→ 一致
- 归属 TRUTH-EP-02：真值 `hive_activity` → 预测 `hive_activity`（AS-s1_standard-02，置信度 0.99）→ 一致
- 归属 TRUTH-EP-03：真值 `uncertain` → 预测 `uncertain`（AS-s1_standard-03，置信度 0.645）→ 一致
- 归属 TRUTH-EP-04：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s1_standard-04，置信度 0.979）→ 一致
- 归属 TRUTH-EP-05：真值 `hive_activity` → 预测 `hive_activity`（AS-s1_standard-05，置信度 0.99）→ 一致
- 归属 TRUTH-EP-06：真值 `uncertain` → 预测 `uncertain`（AS-s1_standard-06，置信度 0.655）→ 一致
- 冻结记录 FZ-s1_standard-01（DI-s1_standard-01）：冻结前延迟=96，耦合=0.447494，冻结期延迟变化=False[Q1_median=96;Q2_median=96;Q3_median=96;Q4_median=96;n=378]，恢复帧=12
- 冻结记录 FZ-s1_standard-02（DI-s1_standard-02）：冻结前延迟=96，耦合=0.423084，冻结期延迟变化=False[Q1_median=96;Q2_median=96;Q3_median=96;Q4_median=96;n=228]，恢复帧=12

### s2_delay_jump — 边界样本：回声延迟突变 + 越界延迟段
- 逐帧状态准确率（滞后判决）：0.9896；原始判决 0.9371；区间投影后 0.9896（共 2497 帧）
- 延迟核对：远单讲稳定帧 MAE=0.2197 （精确率 0.9962，n=528）；全有效帧 MAE=14.8443，精确率=0.812（含双讲干扰帧）；越界真值帧 325，显式标记不可估 322（率 0.9908）
- 耦合核对 EPATH-01：真值 g=0.4，中位估计 0.3993，相对误差 0.0018（477 帧）→ 通过
- 耦合核对 EPATH-02：真值 g=0.4，中位估计 0.401，相对误差 0.0025（49 帧）→ 通过
- 区间 TRUTH-DI-01 ↔ DI-s2_delay_jump-01：起点Δ=-128 采样，终点Δ=256 → 通过
- 归属 TRUTH-EP-01：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s2_delay_jump-01，置信度 0.979）→ 一致
- 归属 TRUTH-EP-02：真值 `hive_activity` → 预测 `hive_activity`（AS-s2_delay_jump-02，置信度 0.99）→ 一致
- 归属 TRUTH-EP-03：真值 `uncertain` → 预测 `uncertain`（AS-s2_delay_jump-03，置信度 0.566）→ 一致
- 归属 TRUTH-EP-04：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s2_delay_jump-04，置信度 0.973）→ 一致
- 归属 TRUTH-EP-05：真值 `hive_activity` → 预测 `hive_activity`（AS-s2_delay_jump-05，置信度 0.99）→ 一致
- 归属 TRUTH-EP-06：真值 `hive_activity` → 预测 `hive_activity`（AS-s2_delay_jump-06，置信度 0.99）→ 一致
- 冻结记录 FZ-s2_delay_jump-01（DI-s2_delay_jump-01）：冻结前延迟=96，耦合=0.394789，冻结期延迟变化=True[Q1_median=96;Q2_median=176;Q3_median=176;Q4_median=176;n=381]，恢复帧=12

### s3_far_strong_near_weak — 边界样本：远端强 / 近端弱
- 逐帧状态准确率（滞后判决）：0.9892；原始判决 0.9764；区间投影后 0.9892（共 2497 帧）
- 延迟核对：远单讲稳定帧 MAE=0.0 （精确率 1.0，n=598）；全有效帧 MAE=1.9107，精确率=0.9766（含双讲干扰帧）；越界真值帧 0，显式标记不可估 0（率 None）
- 耦合核对 EPATH-01：真值 g=0.5，中位估计 0.4998，相对误差 0.0004（598 帧）→ 通过
- 区间 TRUTH-DI-01 ↔ DI-s3_far_strong_near_weak-01：起点Δ=-128 采样，终点Δ=128 → 通过
- 区间 TRUTH-DI-02 ↔ DI-s3_far_strong_near_weak-02：起点Δ=-64 采样，终点Δ=128 → 通过
- 归属 TRUTH-EP-01：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s3_far_strong_near_weak-01，置信度 0.979）→ 一致
- 归属 TRUTH-EP-02：真值 `hive_activity` → 预测 `hive_activity`（AS-s3_far_strong_near_weak-02，置信度 0.93）→ 一致
- 归属 TRUTH-EP-03：真值 `uncertain` → 预测 `uncertain`（AS-s3_far_strong_near_weak-03，置信度 0.692）→ 一致
- 归属 TRUTH-EP-04：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s3_far_strong_near_weak-04，置信度 0.978）→ 一致
- 归属 TRUTH-EP-05：真值 `hive_activity` → 预测 `hive_activity`（AS-s3_far_strong_near_weak-05，置信度 0.923）→ 一致
- 归属 TRUTH-EP-06：真值 `uncertain` → 预测 `uncertain`（AS-s3_far_strong_near_weak-06，置信度 0.697）→ 一致
- 冻结记录 FZ-s3_far_strong_near_weak-01（DI-s3_far_strong_near_weak-01）：冻结前延迟=96，耦合=0.496916，冻结期延迟变化=False[Q1_median=96;Q2_median=96;Q3_median=96;Q4_median=96;n=379]，恢复帧=12
- 冻结记录 FZ-s3_far_strong_near_weak-02（DI-s3_far_strong_near_weak-02）：冻结前延迟=96，耦合=0.460509，冻结期延迟变化=False[Q1_median=96;Q2_median=96;Q3_median=96;Q4_median=96;n=228]，恢复帧=12

### s4_both_active — 边界样本：两端同时活动 + 区间抖动合并 + 长冻结
- 逐帧状态准确率（滞后判决）：0.9732；原始判决 0.8923；区间投影后 0.9864（共 2497 帧）
- 延迟核对：远单讲稳定帧 MAE=0.0 （精确率 1.0，n=598）；全有效帧 MAE=15.4704，精确率=0.7409（含双讲干扰帧）；越界真值帧 0，显式标记不可估 0（率 None）
- 耦合核对 EPATH-01：真值 g=0.42，中位估计 0.4205，相对误差 0.0011（598 帧）→ 通过
- 区间 TRUTH-DI-01 ↔ DI-s4_both_active-01：起点Δ=-64 采样，终点Δ=128 → 通过
- 区间 TRUTH-DI-02 ↔ DI-s4_both_active-02：起点Δ=-64 采样，终点Δ=128 → 通过
- 归属 TRUTH-EP-01：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s4_both_active-01，置信度 0.979）→ 一致
- 归属 TRUTH-EP-02：真值 `hive_activity` → 预测 `hive_activity`（AS-s4_both_active-02，置信度 0.99）→ 一致
- 归属 TRUTH-EP-03：真值 `uncertain` → 预测 `uncertain`（AS-s4_both_active-03，置信度 0.627）→ 一致
- 归属 TRUTH-EP-04：真值 `hive_activity` → 预测 `hive_activity`（AS-s4_both_active-04，置信度 0.99）→ 一致
- 归属 TRUTH-EP-05：真值 `external_echo_leak` → 预测 `external_echo_leak`（AS-s4_both_active-05，置信度 0.979）→ 一致
- 归属 TRUTH-EP-06：真值 `hive_activity` → 预测 `hive_activity`（AS-s4_both_active-06，置信度 0.99）→ 一致
- 归属 TRUTH-EP-07：真值 `uncertain` → 预测 `uncertain`（AS-s4_both_active-07，置信度 0.646）→ 一致
- 冻结记录 FZ-s4_both_active-01（DI-s4_both_active-01）：冻结前延迟=96，耦合=0.42618，冻结期延迟变化=False[Q1_median=96;Q2_median=96;Q3_median=96;Q4_median=109;n=378]，恢复帧=12
- 冻结记录 FZ-s4_both_active-02（DI-s4_both_active-02）：冻结前延迟=96，耦合=0.425625，冻结期延迟变化=False[Q1_median=96;Q2_median=96;Q3_median=96;Q4_median=96;n=228]，恢复帧=12

## 误判归因汇总

| 样本 | 原因 | 状态判决帧 | 延迟估计帧 | 归属冲突段 | 冲突覆盖帧 | 影响区间 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| s1_standard | `delay_estimation_deviation` | 0 | 291 | 0 | 0 | TRUTH-DI-01;TRUTH-DI-02 |
| s1_standard | `energy_ratio_fuzzy_band` | 5 | 0 | 0 | 0 | TRUTH-DI-01 |
| s1_standard | `hysteresis_truncation` | 22 | 0 | 0 | 0 | DI-s1_standard-01;DI-s1_standard-02 |
| s1_standard | `attribution_rule_conflict` | 4 | 0 | 0 | 0 | TRUTH-DI-01 |
| s2_delay_jump | `delay_estimation_deviation` | 2 | 176 | 0 | 0 | DI-s2_delay_jump-01;TRUTH-DI-01 |
| s2_delay_jump | `energy_ratio_fuzzy_band` | 0 | 0 | 0 | 0 | — |
| s2_delay_jump | `hysteresis_truncation` | 24 | 0 | 0 | 0 | DI-s2_delay_jump-01 |
| s2_delay_jump | `attribution_rule_conflict` | 0 | 0 | 0 | 0 | — |
| s3_far_strong_near_weak | `delay_estimation_deviation` | 0 | 28 | 0 | 0 | TRUTH-DI-01 |
| s3_far_strong_near_weak | `energy_ratio_fuzzy_band` | 4 | 0 | 0 | 0 | — |
| s3_far_strong_near_weak | `hysteresis_truncation` | 23 | 0 | 0 | 0 | DI-s3_far_strong_near_weak-01;DI-s3_far_strong_near_weak-02 |
| s3_far_strong_near_weak | `attribution_rule_conflict` | 0 | 0 | 0 | 0 | — |
| s4_both_active | `delay_estimation_deviation` | 16 | 346 | 0 | 0 | TRUTH-DI-01;TRUTH-DI-02 |
| s4_both_active | `energy_ratio_fuzzy_band` | 11 | 0 | 0 | 0 | TRUTH-DI-01 |
| s4_both_active | `hysteresis_truncation` | 30 | 0 | 0 | 0 | DI-s4_both_active-01;DI-s4_both_active-02 |
| s4_both_active | `attribution_rule_conflict` | 10 | 0 | 0 | 0 | TRUTH-DI-01;TRUTH-DI-02 |

## 逻辑自检与确定性
- ✅ `hysteresis_enter_confirm`：输出序列=['far_only', 'far_only', 'double', 'double', 'double', 'double', 'far_only', 'far_only', 'double']
- ✅ `hysteresis_exit_hold`：退出保持输出=['double', 'double', 'double', 'far_only']
- ✅ `interval_gap_merge`：accepted=[(5, 32, ((5, 14), (23, 32)))]
- ✅ `interval_min_duration_drop`：dropped=[(53, 54, 'dropped_short')]
- ✅ `delay_search_96`：d_true=96 status=ok est=96
- ✅ `delay_search_224`：d_true=224 status=outside_search_range est=-1 scan_peak=224
- ✅ 重复运行字节级一致：比较 44 个文件，差异 []

## 验收检查明细（失败项）
- 全部关键检查项通过。

### 软诊断项（已知边界干扰，详见 misjudgments 归因）
- ⚠️ `s1_standard:delay_mae_all_ok<=6_samples_diagnostic`：all-ok MAE=13.5875 exact=0.7667；含双讲蜂声干扰帧，偏差已计入 misjudgments 归因
- ⚠️ `s2_delay_jump:delay_mae_all_ok<=6_samples_diagnostic`：all-ok MAE=14.8443 exact=0.812；含双讲蜂声干扰帧，偏差已计入 misjudgments 归因
- ⚠️ `s4_both_active:delay_mae_all_ok<=6_samples_diagnostic`：all-ok MAE=15.4704 exact=0.7409；含双讲蜂声干扰帧，偏差已计入 misjudgments 归因
