# RootBatch 验收摘要

- 总体通过：**True**
- 生成时间(UTC)：2026-12-10T22:55:22.656805+00:00
- Python 3.14.4 / torch 2.15.0+cpu / numpy 2.5.5

## 对齐矩阵

| 用例 | 规模 | 预算 | 窗口上限 | 顺序 | 类别不一致 | 一致率 | maxProbRel | maxPosRel | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| align-edge-b32 | edge | 32 | 0 | source | 0 | 1.000000 | 7.15e-15 | 7.19e-15 | PASS |
| align-edge-b64 | edge | 64 | 0 | source | 0 | 1.000000 | 7.15e-15 | 7.19e-15 | PASS |
| align-edge-b128 | edge | 128 | 0 | source | 0 | 1.000000 | 7.15e-15 | 7.19e-15 | PASS |
| align-base-b96 | base | 96 | 0 | source | 0 | 1.000000 | 1.43e-14 | 7.09e-15 | PASS |
| align-base-b192 | base | 192 | 0 | source | 0 | 1.000000 | 1.43e-14 | 7.09e-15 | PASS |
| align-base-b384 | base | 384 | 0 | source | 0 | 1.000000 | 1.43e-14 | 7.14e-15 | PASS |
| align-triple-b192 | triple | 192 | 0 | source | 0 | 1.000000 | 1.95e-14 | 7.18e-15 | PASS |
| align-triple-b384 | triple | 384 | 0 | source | 0 | 1.000000 | 1.95e-14 | 7.18e-15 | PASS |
| align-triple-b768 | triple | 768 | 0 | source | 0 | 1.000000 | 1.95e-14 | 7.18e-15 | PASS |
| order-source | base | 192 | 0 | source | 0 | 1.000000 | 1.43e-14 | 7.09e-15 | PASS |
| order-shuffle | base | 192 | 0 | shuffle | 0 | 1.000000 | 1.43e-14 | 7.09e-15 | PASS |
| order-reverse | base | 192 | 0 | reverse | 0 | 1.000000 | 1.43e-14 | 7.09e-15 | PASS |
| pad-zero | base | 192 | 0 | source | 0 | 1.000000 | 1.43e-14 | 7.09e-15 | PASS |
| pad-nonzero-m17p31 | base | 192 | 0 | source | 0 | 1.000000 | 1.43e-14 | 7.09e-15 | PASS |
| cap-edge-w2 | edge | 64 | 2 | source | 0 | 1.000000 | 7.15e-15 | 7.19e-15 | PASS |
| cap-edge-w1 | edge | 64 | 1 | source | 0 | 1.000000 | 7.15e-15 | 5.27e-15 | PASS |
| cap-base-w8 | base | 192 | 8 | source | 0 | 1.000000 | 1.78e-14 | 7.09e-15 | PASS |
| cap-base-w4 | base | 192 | 4 | source | 0 | 1.000000 | 1.78e-14 | 7.09e-15 | PASS |
| cap-triple-w24 | triple | 384 | 24 | source | 0 | 1.000000 | 1.95e-14 | 7.18e-15 | PASS |
| cap-triple-w10 | triple | 384 | 10 | source | 0 | 1.000000 | 1.95e-14 | 7.18e-15 | PASS |

## 资源测量

- base: ratio=1.152 packed=0.0453s seq=0.0393s RSS=268.8MiB gate=None ()
- triple: ratio=0.701 packed=0.0598s seq=0.0853s RSS=328.1MiB gate=None ()

## 不变性与归属

- 填充分量 0 vs -17.31：{"common_sequence_count": 240, "class_mismatch_count": 0, "max_prob_abs_diff": 0.0, "max_position_rel_drift": 0.0, "window_intermediate_rel_drift": 0.0, "order_drift_tol": 1e-05, "window_drift_within_tol": true, "identical": true, "pad_values": {"zero": 0.0, "nonzero_fixed": -17.31}, "passed": true}
- 入场顺序漂移：{"source_vs_shuffle": {"common_sequence_count": 240, "class_mismatch_count": 0, "max_prob_abs_diff": 0.0, "max_position_rel_drift": 0.0, "window_intermediate_rel_drift": 0.0, "order_drift_tol": 1e-05, "window_drift_within_tol": true, "identical": true}, "source_vs_reverse": {"common_sequence_count": 240, "class_mismatch_count": 0, "max_prob_abs_diff": 0.0, "max_position_rel_drift": 0.0, "window_intermediate_rel_drift": 0.0, "order_drift_tol": 1e-05, "window_drift_within_tol": true, "identical": true}, "max_window_intermediate_rel_drift": 0.0, "tolerance": 1e-05, "passed": true}
- CLI 冒烟：returncode=0
- 单元测试：passed=True

