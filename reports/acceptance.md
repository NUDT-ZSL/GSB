# 城市废物收运归属内核验收报告

- 总体结论: **PASS**
- 生成时间: 2026-12-09T16:17:29Z
- 编译器: g++ (Ubuntu 15.2.0-16ubuntu1) 15.2.0

## 业务闸门

| 检查 | 实测 | 界限 | 结论 |
| --- | --- | --- | --- |
| r1_reference_zero_difference | `true` | `true` | PASS |
| r2_boundary_stress_unique | `{"boundary_ratio": 0.31, "without_ownership": 0, "ambiguous": 0}` | `{"boundary_ratio_min": 0.25, "without_ownership": 0, "ambiguous": 0}` | PASS |
| r3_summary_self_consistent | `true` | `true` | PASS |
| r7_evidence_one_to_one | `true` | `true` | PASS |
| r8_edge_configurations | `true` | `true` | PASS |
| r8_hole_interior_not_counted | `true` | `true` | PASS |
| r1_same_container_weight_consistent | `{"groups": 31942, "max_distinct_areas": 1}` | `1` | PASS |
| r4_throughput_speedup | `{"speedup": 32.527796453440494, "fast_events_per_sec": 1255732.557, "naive_events_per_sec": 38604.907}` | `{"speedup_min": 3.0}` | PASS |
| r4_batch_p95 | `{"fast_p95_ms": 2.078692, "naive_median_ms": 52.275095, "ratio": 0.03976448058104916, "allowed_ratio": 1.5}` | `{"allowed_ratio_max": 1.5, "hard_max": 1.5}` | PASS |
| r4_external_wall_speedup | `{"speedup": 8.32703237059566, "fast_s": 0.1050472280003305, "naive_s": 0.8747316680000949}` | `{"speedup_min": 3.0}` | PASS |
| r5_peak_rss_ratio | `{"fast_base_kb": 5844, "naive_base_kb": 5692, "ratio": 1.0267041461700632}` | `{"ratio_max": 1.6}` | PASS |
| r5_4x_memory_growth | `{"base_kb": 5844, "scale4x_kb": 5732, "ratio": 0.9808350444900753}` | `{"ratio_max": 1.3}` | PASS |
| r6_split_order_consistency | `{"differences": 0, "summaries_equal": true, "state_hits": 32000, "events": 32000}` | `{"differences": 0, "summaries_equal": true}` | PASS |
| r5_reuse_peak_rss_ratio | `{"reuse_kb": 8464, "naive_base_kb": 5692, "ratio": 1.4869992972593113}` | `{"ratio_max": 1.6}` | PASS |
| r6_geometry_change_full_equivalence | `{"reuse_vs_full_differences": 0, "state_invalidated": true, "reference_differences": 0}` | `{"differences": 0, "state_invalidated": true}` | PASS |
| r6_event_content_change_full_equivalence | `{"reuse_vs_full_differences": 0, "state_hits": 25609, "state_misses": 6391, "reference_differences": 0}` | `{"differences": 0, "hits": ">0", "misses": ">0"}` | PASS |

## 关键实测

- 基准吞吐: 快速 1,255,733 events/s；逐事件重算 38,605 events/s；倍数 32.528x。
- 批次尾耗时: 快速 P95 2.079 ms；基线中位 52.275 ms；比值 0.040（允许 1.500）。
- 外部墙钟: 快速 0.105s；逐事件重算 0.875s；倍数 8.327x。
- RSS: 快速基准 5844 KiB；重算基准 5692 KiB；4×事件 5732 KiB；比值 1.027；4×增长 0.981。
- 状态复用 RSS: 8464 KiB；相对基线 1.487。
- 差异清单: `reports/diff-list.json`，差异数 0。

## 剖面

| 剖面 | 事件 | 边界数 | 边界占比 | 差异 | 证据缺失/孤立 |
| --- | --- | --- | --- | --- | --- |
| base | 32000 | 1920 | 0.060 | 0 | 0/0 |
| boundary25 | 32000 | 9920 | 0.310 | 0 | 0/0 |
| empty | 0 | 0 | 0.000 | 0 | 0/0 |
| single | 1 | 0 | 0.000 | 0 | 0/0 |
| samepoint | 240 | 0 | 0.000 | 0 | 0/0 |
| triangle | 120 | 80 | 0.667 | 0 | 0/0 |
| nearhole | 240 | 100 | 0.417 | 0 | 0/0 |
| scale4x | 128000 | 7680 | 0.060 | 0 | 0/0 |

