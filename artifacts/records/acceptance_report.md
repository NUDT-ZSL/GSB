# DFK 距离场内核对账验收记录

生成时间（UTC）：2026-12-10T02:58:03+00:00
机器：Intel(R) Core(TM) i7-14650HX；逻辑 CPU 24；内存 8012752 KiB

## 总体结论

- 总判定：**PASS**
- 逐格对账：222 份掩膜、52253761 格；距离差异 0，归属差异 0
- 顺序/分批对账：跨提交距离差异 0，等距/归属翻转 0，指定等距格翻转 0
- 重复批次文件哈希：64 个文件比较，不一致 0
- 内存尺寸倍率：256→2048 流式探针峰值 4672→12572 KiB，比率 2.691（限 3.0）

## 同轮性能与尾耗时

| 负载 | 调用数 | 线程 | 吞吐(份/s) | P50(ms) | P95(ms) | P99(ms) | 峰值RSS(KiB) | 判定 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| main_512 | 384 | 12 | 456.53 | 23.560 | 39.995 | 52.176 | 79836 | relaxed |
| sparse_512 | 192 | 8 | 437.57 | 16.758 | 20.104 | 26.783 | 53716 | strict |
| dense_512 | 192 | 8 | 393.75 | 18.259 | 25.467 | 28.245 | 53052 | relaxed |
| extreme_512 | 192 | 8 | 568.43 | 14.321 | 23.442 | 28.965 | 52096 | strict |
| repeat_run_1 | 256 | 8 | 446.10 | 16.072 | 20.697 | 23.160 | 52292 | strict |
| repeat_run_2 | 256 | 8 | 423.63 | 17.052 | 22.070 | 24.462 | 53508 | strict |
| memory_full_256 | 1 | 1 | 195.73 | 4.821 | 4.821 | 4.821 | 5668 | informational-memory-probe |
| memory_full_2048 | 1 | 1 | 3.07 | 322.764 | 322.764 | 322.764 | 90296 | informational-memory-probe |

严格档要求：≥400 份 512×512/s 且 P95≤25ms；放宽档：≥260 份/s 且 P95≤40ms。每一行的吞吐与 P95 来自同一次 `dfkctl bench` 连续运行报告。
`memory_full_256/2048` 是单份全量字段保守内存/延迟探针，不参与 512 份批次吞吐判据；256→2048 倍率以 `memory_scaling.json` 的流式探针为准。

## 证据文件

- `verification_correctness.json`、`verification_sparse_512.json`、`verification_dense_512.json`、`verification_extreme_512.json`
- `order_invariance.json` 与 `order-runs/`（8 种顺序/分批输出及 `batch_index.json`）
- `repeat_batch_check.json`、`repeat-run-1/`、`repeat-run-2/`
- `performance_table.json` 与 `performance_*.json`、`logs/bench_*.log`
- `memory_scaling.json`、`performance_memory_stream_256.json`、`performance_memory_stream_2048.json`
- `logs/cpp_unit_test.log`、`logs/build.log`、`generate.log`（根目录另存同名摘要副本）
- `final_acceptance_console.log`：最终全项 PASS 运行的控制台 JSON
