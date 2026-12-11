# 海洋浮标 LoRA 合并验收报告

- 生成时间：2026-12-11T16:39:24.049335+00:00
- 总体结论：**通过**
- 基座：4 层，hidden=64，heads=4，intermediate=128，vocab=102
- 验收样本：600 条

## 1. 适配器读取与维度校验

| 适配器 | 任务 | rank | alpha | target 数 | 声明缩放 |
|---|---|---:|---:|---:|---:|
| repair | repair | 16 | 48 | 13 | 3 |
| sea_state | sea_state | 8 | 16 | 14 | 2 |
| sensor | sensor | 4 | 4 | 10 | 1 |

维度错误自检：`E_ADAPTER_SHAPE`，定位适配器 `corrupt_declaration_demo`。

## 2. 三类任务准确率

| 任务 | 基线适配器 | 单独适配器基线 | 合并后 | 下降 (pp) | 样本数 | ≤1.5pp |
|---|---|---:|---:|---:|---:|---|
| sea_state | sea_state | 0.9368 | 0.9368 | 0.000 | 554 | 是 |
| sensor | sensor | 1.0000 | 1.0000 | 0.000 | 520 | 是 |
| repair | repair | 0.9977 | 0.9977 | 0.000 | 444 | 是 |

## 3. 落盘/重载一致性

逐元素最大差异 `0.000e+00`（要求 ≤1e-6），三类判定完全一致：是。

## 4. 合并顺序与缩放系数回放

| 任务 | 最差 | 最好 | 跨度 (pp) | 最差下降 (pp) | 结果 |
|---|---:|---:|---:|---:|---|
| sea_state | 0.9368 | 0.9368 | 0.000 | 0.000 | 通过 |
| sensor | 1.0000 | 1.0000 | 0.000 | 0.000 | 通过 |
| repair | 0.9977 | 0.9977 | 0.000 | 0.000 | 通过 |

回放场景数：18；所有场景合并权重一致：是。

## 5. 基座参数差异预算

| 场景 | 实际最大差异 | 准确率下降上限 | 结果 |
|---|---:|---:|---|
| near_1e_6 | 1.006e-06 | 0.000pp / 1.5pp | 通过 |
| at_1e_3 | 9.990e-04 | 0.000pp / 0.5pp | 通过 |
| 超过 1e-3 | 拒绝 | 业务错误码 `E_BASE_DIFF_BUDGET` | 通过 |

## 6. 冲突判定与人工复核

预测冲突样本 135 / 600 (22.50%)，≤30%：是。

| 策略 | 比例 | 复核数 | 真冲突命中率 | 判定改判率 | 覆盖全部冲突类型 | 最大归因占比 |
|---|---:|---:|---:|---:|---|---:|
| low_ratio_5pct | 5.00% | 30 | 50.0% | 50.0% | 不适用 | 63.3% |
| coverage_7pct | 7.00% | 42 | 76.2% | 23.8% | 是 | 69.0% |

## 7. 耗时与峰值内存

端到端耗时 `49.07s`，峰值 RSS `150.5 MiB`；允许组合：≤384 MiB / ≤240s。

## 8. 样本完整性与不一致清单

样本总数 600；不一致条目 282；清单 SHA256 `1b6de56f70e3e082886965ee858f5b8a86093de80be7852ecc5fe44a19dd0a15`。

| 任务 | 有效标注 | 缺失 | 覆盖率 |
|---|---:|---:|---:|
| sea_state | 554 | 46 | 92.33% |
| sensor | 520 | 80 | 86.67% |
| repair | 444 | 156 | 74.00% |

## 业务错误码

- `E_ADAPTER_CONFIG`：适配器配置缺失或字段非法
- `E_ADAPTER_RANK`：声明的 rank 非法
- `E_ADAPTER_SCALE`：声明的 alpha/缩放系数非法
- `E_ADAPTER_TARGET`：目标模块不在基座配置中
- `E_ADAPTER_SHAPE`：LoRA A/B 维度与 rank 或基座模块不匹配
- `E_ADAPTER_KEY`：适配器张量键与 target_modules 不一致
- `E_BASE_DIM`：基座模块维度非法
- `E_LABEL_MISSING`：样本缺少任务所需标注，排除并计入不一致清单
- `E_BASE_DIFF_BUDGET`：基座参数差异预算越界
- `E_RELOAD_MISMATCH`：落盘/重载一致性失败
- `E_ACCEPTANCE_FAILED`：验收未通过

## 检查明细

| 检查 | 结果 |
|---|---|
| base_weight_keys_match_config | PASS |
| sample_batch_is_600_with_traceable_ids | PASS |
| all_three_adapters_loaded_and_dimensionally_valid | PASS |
| dimension_mismatch_is_rejected_with_adapter_id | PASS |
| uncovered_base_modules_are_not_invented | PASS |
| single_adapter_only_modules_are_merged | PASS |
| three_task_accuracy_drop_each_at_most_1_5pp | PASS |
| save_reload_diff_le_1e_6_and_predictions_identical | PASS |
| order_and_scale_span_at_most_2pp_per_task_and_within_1_5pp | PASS |
| order_and_scale_merge_weights_are_canonical | PASS |
| base_diff_near_1e_6_accuracy_within_1_5pp | PASS |
| base_diff_at_1e_3_accuracy_drop_at_most_0_5pp | PASS |
| base_diff_over_1e_3_rejected | PASS |
| predicted_conflict_share_at_most_30_percent | PASS |
| review_low_ratio_yield_and_diversity | PASS |
| review_coverage_mode_types_and_diversity | PASS |
| review_list_does_not_change_accuracy_denominator | PASS |
| missing_labels_excluded_and_inconsistency_list_is_static | PASS |
| runtime_and_peak_memory_combination | PASS |
