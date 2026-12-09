# 航天器试验步骤多进程训练放行复验报告

**裁定：RELEASE**

- 总体通过：`True`
- Python：`3.14.4`；PyTorch：`2.15.0+cpu`；NumPy：`2.5.5`
- 运行环境：`Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43`，CPU 核数 `24`

## 门槛结果

| 要求 | 结果 | 关键证据 |
| --- | --- | --- |
| R1_exactly_once_output_identity | PASS | daily ids/outputs match; matrix id order and zero duplicate/missing/cancel inclusion; daily max logit diff=0.000e+00 |
| R2_shared_gradient_accounts | PASS | max gradient abs diff=0.000e+00 <= 1e-5; window path/reduction accounts equal; virtual duplicate positions=0; first violation locator available |
| R3_optimizer_commit_windows | PASS | Four microbatch/window grids have one commit per window, equal parameter version sequence and equal tail counts. |
| R4_upper_stress_weighted_stats | PASS | stress short=326/378, high-padding=206/378; max weighted relative error=0.000e+00 <= 1e-3 |
| R5_time_memory_budget | PASS | time ratio=1.694 <= 4.0; peak total RSS=1122.8 MiB <= 1536 MiB |
| R6_repeat_and_arrival_replay | PASS | two standard rounds canonical artifact hashes equal=True; alt arrival matches reference and alt repeat hashes equal=True; order effect changed=378 steps |
| R7_attribution_quota_credentials | PASS | Canceled-step and post-cancel retransmit duplicate faults locate to separate experiments; attribution and quota tables cross-read. |
| R8_boundary_batches | PASS | single_parameter_fragment:PASS finite=True flags=True padding_zero=None; all_padding_positions:PASS finite=True flags=True padding_zero=True; steps_lt_microbatch:PASS finite=True flags=True padding_zero=None; equal_fragment_lengths:PASS finite=True flags=True padding_zero=None; single_step:PASS finite=True flags=True padding_zero=None; mixed_boundary_tail:PASS finite=True flags=True padding_zero=None |
| R9_ledger_readback_and_fault_localization | PASS | All 4 injected reduction/commit faults detected with window/process/step location; daily ledger rows gradient=170, commits=10. |

## 矩阵摘要

| 语料 | microbatch | 累积窗口 | 比对 | 输出最大差 | 梯度最大差 | 加权相对误差 | 提交 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| stress_max | 4 | 2 | PASS | 0.000e+00 | 0.000e+00 | 0.000e+00 | 48 |
| stress_max | 4 | 4 | PASS | 0.000e+00 | 0.000e+00 | 0.000e+00 | 24 |
| stress_max | 8 | 2 | PASS | 0.000e+00 | 0.000e+00 | 0.000e+00 | 24 |
| stress_max | 8 | 4 | PASS | 0.000e+00 | 0.000e+00 | 0.000e+00 | 12 |

## 资源
- 墙钟比值：`1.694x`（限 `<= 4.0x`），基线中位 `0.9969s`，并行中位 `1.6888s`。
- 进程树峰值 RSS 合计：`1122.8 MiB`（限 `<= 1536 MiB`）。

## 可复验证据
- `daily_comparison`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/daily_comparison.json`
- `matrix_directory`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance`
- `repeat_consistency`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/repeat_consistency.json`
- `arrival_order_comparison`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/arrival_order_comparison.json`
- `boundary_report`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/boundary_report.json`
- `resource_report`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/resource_report.json`
- `fault_diagnosis`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/fault_diagnosis.json`
- `attribution_diagnosis`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/attribution_diagnosis.json`
- `release_decision`：`/home/liang/feedback/uid42a8691e-default-1242/reports/release_decision.json`
- `acceptance_markdown`：`/home/liang/feedback/uid42a8691e-default-1242/reports/acceptance/acceptance_report.md`

## 故障定位演练
- `duplicate_shared_gradient`：检出 `True`；定位 `{"fault_event": {"first_step_id": "BND-MIXED_BOUNDARY_TAIL-0003", "microbatch_id": "MB-0003", "type": "duplicate_shared_gradient", "window_id": 1, "worker_rank": 1}, "limit": 1e-05, "max_abs_diff": 0.26417943835258484, "microbatch_id": "MB-0003", "parameter": "shared_core.value_proj.weight", "path_step_ids": ["BND-MIXED_BOUNDARY_TAIL-0002"], "process_id": "worker-1", "step_id": "BND-MIXED_BOUNDARY_TAIL-0003", "window_id": 1, "worker_rank": 1}`
- `missing_shared_gradient`：检出 `True`；定位 `{"fault_event": {"first_step_id": "BND-MIXED_BOUNDARY_TAIL-0003", "microbatch_id": "MB-0003", "type": "missing_shared_gradient", "window_id": 1, "worker_rank": 1}, "limit": 1e-05, "max_abs_diff": 0.26417943835258484, "microbatch_id": "MB-0003", "parameter": "shared_core.value_proj.weight", "path_step_ids": ["BND-MIXED_BOUNDARY_TAIL-0002"], "process_id": "worker-1", "step_id": "BND-MIXED_BOUNDARY_TAIL-0003", "window_id": 1, "worker_rank": 1}`
- `double_optimizer_commit`：检出 `True`；定位 `{"drift": "duplicate_commit", "microbatch_id": "MB-0002", "parallel_commit_count": 2, "parallel_version_after": 2, "reference_commit_count": 1, "reference_version_after": 2, "step_id": "BND-MIXED_BOUNDARY_TAIL-0002", "window_id": 1, "worker_rank": 0}`
- `missing_optimizer_commit`：检出 `True`；定位 `{"drift": "missing_commit", "microbatch_id": "MB-0002", "parallel_commit_count": 0, "parallel_version_after": null, "reference_commit_count": 1, "reference_version_after": 2, "step_id": "BND-MIXED_BOUNDARY_TAIL-0002", "window_id": 1, "worker_rank": 0}`

## 归属凭据
- 干净解析通过：`True`；重复事件抑制 `24`；撤销交付 `16`；配额凭据 `400`。
- 取消步骤误计定位到 `EXP-T02` / `STEP-T02-0350`。
- 取消后补传重复定位到 `EXP-T05` / `STEP-T05-0005`。
