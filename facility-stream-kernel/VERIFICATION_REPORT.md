# 流式工具调用增量渲染内核验收报告

- 生成时间（UTC）：`2026-12-08T17:38:47.420038+00:00`
- Python：`3.14.4`
- 平台：`Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43`
- 验收结论：**全部通过**（20/20）

## 实测容量与资源

| 指标 | 实测 | 门槛 | 结果 |
| --- | ---: | ---: | --- |
| 逐片段处理数 | 220,000 | ≥ 200,000 | PASS |
| 端到端吞吐（含固定种子生成） | 190,676.3 片段/秒 | ≥ 8,000 片段/秒 | PASS |
| 最长单片段处理 | 0.908 ms | ≤ 40 ms | PASS |
| 进程峰值内存 | 50.7 MiB（51,924 KiB） | ≤ 192 MiB | PASS |

## 验收项

| 检查项 | 结果 | 关键证据 |
| --- | --- | --- |
| canonical: four landing classes and exact boundaries | PASS | matched=8; total_plans=8; accuracy=1.0; category_counts={'tool_name_middle': 2, 'arguments_middle': 2, 'nested_arguments_middle': 2, 'after_finish': 2} |
| canonical: cancellation release equals rendered amount | PASS |  |
| canonical: uncancelled calls match one-shot reference | PASS | compared_calls=3; differing_calls=0 |
| canonical: capacity curve recomputes from persisted accounts | PASS | mismatch_count=0 |
| canonical: persisted lifecycle records contain required fields | PASS |  |
| capacity: four landing classes and exact boundaries | PASS | matched=48; total_plans=48; accuracy=1.0; category_counts={'tool_name_middle': 12, 'arguments_middle': 12, 'nested_arguments_middle': 12, 'after_finish': 12} |
| capacity: cancellation release equals rendered amount | PASS |  |
| capacity: uncancelled calls match one-shot reference | PASS | compared_calls=0; differing_calls=0 |
| capacity: 40+ calls and 8-slot peak | PASS | call_count=48; max_used_slots=8; max_queued_calls=40 |
| capacity: FIFO admission order has zero inversions | PASS | inversion_count=0 |
| capacity: queued admission within one fragment cycle after release | PASS | queued_admission_count=40; max_release_to_admit_gap_fragment_cycles=0 |
| capacity: no slot oversubscription and zero residual at end | PASS |  |
| capacity: capacity curve recomputes from persisted accounts | PASS | mismatch_count=0 |
| capacity: persisted lifecycle records contain required fields | PASS |  |
| determinism: same seed and timeline produce identical ledgers | PASS | field_diff_count=0 |
| pause/resume: resumed ledger equals one-shot feeding | PASS | difference_count=0 |
| performance: at least 200000 fragments fed one-by-one | PASS |  |
| performance: throughput >= 8000 fragments/s | PASS | throughput_fragments_per_second=190676.292 |
| performance: max single-fragment processing <= 40 ms | PASS | max_single_fragment_process_ms=0.9076 |
| performance: peak process RSS <= 192 MiB | PASS | peak_rss_mib=50.707 |

## 可回看记录

- `records/canonical/`：四类落点、逐调用账目、释放清单、分类、真值和全量容量曲线。
- `records/capacity/`：48 调用、8 槽位、40 个排队准入和 FIFO 逆序核对。
- `records/determinism/run-a/` 与 `run-b/`：同种子重复运行的逐字段一致记录。
- `records/benchmark/benchmark.json`：220,000 片段性能与峰值内存。
- `records/verification_report.json`：机器可读完整验收结果。
