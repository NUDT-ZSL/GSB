# 包裹分片推理核验报告

- 裁定：**GO_LIVE**
- 运行批次矩阵：`accept-20261209T160826`
- 生成时间（UTC）：2026-12-09T16:12:33.178519+00:00
- 内核版本：`parcel-shard-kernel 1.0.0`

## 闸门汇总

| 闸门 | 要求 | 实测 | 结论 |
|---|---|---|---|
| 逐样本标签与置信度 | N=1/2/4/8 及多种顺序；标签全一致，相对偏差≤1e-4，N≥4 p99≤1e-5 | 案例 30，标签错配 0，归属错配 0，最大相对偏差 0.000e+00，最大 p99 0.000e+00 | 通过 |
| 归属与跨切分一致 | 归属错配 0；条码集合相同；同包裹跨切分逐字段一致 | 比对样本 19200，字段不一致 0，条码集合异常 0 | 通过 |
| 分片快照版本 | 版本/指纹一致，拒绝跨版本混用 | 校验快照 30，账目复算 30，异常 [] | 通过 |
| 耗时与内存互换 | S≥2.5；R≤min(2.6, 2.0+0.4(S-2.5)) | S=3.157，PSS 内存比=1.549，允许上限=2.263，单进程峰值 RSS 比=0.923 | 通过 |
| 四倍扩样 | 时间增长≤3.2，内存增长≤2.2，偏差/归属不变 | 时间增长=2.842，PSS 内存增长=1.035 | 通过 |

## 性能观测

- 单进程全量串行参考中位计时（5 次）：`0.919s`
- 分片配置中位数墙钟（5 次独立进程池）：`0.291s`
- 加速比：`3.157x`
- 参考峰值 PSS：`248.7 MiB`
- 分片进程树峰值 PSS：`385.1 MiB`
- 最大单进程峰值 RSS：`240.0 MiB`；参考峰值 RSS：`260.0 MiB`

## 四倍扩样观测

- 基准批次墙钟中位数：`0.291s`；四倍批次：`0.828s`；增长 `2.842x`
- 基准进程树 PSS 峰值：`385.1 MiB`；四倍批次：`398.6 MiB`；增长 `1.035x`

## 逐轮案例

| 批次 | 案例 | 片数 | 投递顺序 | 片内顺序 | 墙钟(s) | 最大相对偏差 | p99 | 标签错配 | 归属错配 | 结论 |
|---|---|---:|---|---|---:|---:|---:|---:|---:|---|
| base | n01_delivery_forward | 1 | shuffle:20261209 | delivery_forward | 1.034 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n01_reverse | 1 | shuffle:20261209 | reverse | 0.907 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n02_delivery_forward | 2 | shuffle:20261209 | delivery_forward | 0.522 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n02_reverse | 2 | shuffle:20261209 | reverse | 0.506 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n04_delivery_forward | 4 | shuffle:20261209 | delivery_forward | 0.322 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n04_reverse | 4 | shuffle:20261209 | reverse | 0.331 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n08_delivery_forward | 8 | shuffle:20261209 | delivery_forward | 0.259 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n08_reverse | 8 | shuffle:20261209 | reverse | 0.292 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n04_hash_delivery_alt | 4 | shuffle:77123 | hash | 0.365 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | n08_id_sort_delivery_alt | 8 | shuffle:77124 | sample_id_asc | 0.268 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | perf_n08_reverse_r0 | 8 | shuffle:20261209 | reverse | 0.271 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | perf_n08_reverse_r1 | 8 | shuffle:20261209 | reverse | 0.296 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | perf_n08_reverse_r2 | 8 | shuffle:20261209 | reverse | 0.326 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | perf_n08_reverse_r3 | 8 | shuffle:20261209 | reverse | 0.271 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| base | perf_n08_reverse_r4 | 8 | shuffle:20261209 | reverse | 0.291 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n01_delivery_forward | 1 | shuffle:20261209 | delivery_forward | 3.634 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n01_reverse | 1 | shuffle:20261209 | reverse | 4.006 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n02_delivery_forward | 2 | shuffle:20261209 | delivery_forward | 2.188 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n02_reverse | 2 | shuffle:20261209 | reverse | 2.085 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n04_delivery_forward | 4 | shuffle:20261209 | delivery_forward | 1.179 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n04_reverse | 4 | shuffle:20261209 | reverse | 1.153 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n08_delivery_forward | 8 | shuffle:20261209 | delivery_forward | 0.847 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n08_reverse | 8 | shuffle:20261209 | reverse | 0.866 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n04_hash_delivery_alt | 4 | shuffle:77123 | hash | 1.174 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | n08_id_sort_delivery_alt | 8 | shuffle:77124 | sample_id_asc | 0.847 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | perf_n08_reverse_r0 | 8 | shuffle:20261209 | reverse | 0.843 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | perf_n08_reverse_r1 | 8 | shuffle:20261209 | reverse | 0.817 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | perf_n08_reverse_r2 | 8 | shuffle:20261209 | reverse | 0.860 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | perf_n08_reverse_r3 | 8 | shuffle:20261209 | reverse | 0.803 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |
| scaled | perf_n08_reverse_r4 | 8 | shuffle:20261209 | reverse | 0.828 | 0.000e+00 | 0.000e+00 | 0 | 0 | 通过 |

## 产物与复算

- `final_verdict_json`: `artifacts/parcel-shard-kernel/acceptance/accept-20261209T160826/final_verdict.json`
- `acceptance_report_markdown`: `artifacts/parcel-shard-kernel/acceptance/accept-20261209T160826/ACCEPTANCE_REPORT.md`
- `stable_final_verdict_json`: `artifacts/parcel-shard-kernel/final_verdict.json`
- `stable_acceptance_report_markdown`: `artifacts/parcel-shard-kernel/ACCEPTANCE_REPORT.md`
- `latest_acceptance_symlink`: `artifacts/parcel-shard-kernel/latest-acceptance`
- `base_matrix_summary`: `artifacts/parcel-shard-kernel/runs/base/accept-20261209T160826/matrix_summary.json`
- `scaled_matrix_summary`: `artifacts/parcel-shard-kernel/runs/scaled/accept-20261209T160826/matrix_summary.json`
- `base_reference_account`: `artifacts/parcel-shard-kernel/runs/reference/base/reference.jsonl`
- `scaled_reference_account`: `artifacts/parcel-shard-kernel/runs/reference/scaled/reference.jsonl`

复跑命令：

```bash
python3 -m parcel_shard_kernel.cli acceptance --root artifacts/parcel-shard-kernel --base-samples 256 --scale-factor 4 --production-shards 8 --performance-repeats 5 --reference-threads 1 --reference-timing-repeats 5
```

每个案例目录均包含 `snapshot.json`、`sample_account.csv`、`deviation_list.csv`、`ownership_map.csv`、
`sample_results.jsonl`、`run_report.json` 与 `recomputed_verification.json`。
