# 海洋滑翔机流式归属内核 · 验收摘要

最终判定：**ALL GATES PASS**

## 运行环境

- 工具链：`g++ (Ubuntu 15.2.0-16ubuntu1) 15.2.0`
- CMake：`cmake version 3.30.5`
- 机器：x86_64，CPU 核数 24，内存 7825.0 MiB
- 固定种子：`20261209`；基准重复：7

> 性能口径：第 4 项稳态吞吐闸门采用 `burst_large` 突发大块稳态馈送；四类切分的吞吐、p99 与 RSS 全部记录在下表，p99 尾块闸门对四类模式逐一生效。逐字节/半标签模式同时是跨块正确性压力路径。

## 门槛总览

- PASS `correctness_zero_difference`
- PASS `all_pending_boundary_checks_zero_mismatch`
- PASS `edge_cases_pass`
- PASS `tail_p99_within_1_3_reference_block_average`
- PASS `steady_bulk_throughput_speedup_at_least_1_5`
- PASS `four_mode_throughput_p99_rss_records_present`
- PASS `performance_exchange_speed_floor_at_least_1_3`
- PASS `memory_absolute_limit_pass`
- PASS `triple_document_rss_growth_at_most_15_percent`
- PASS `rss_growth_meets_exchange_tightened_limit`
- PASS `overall_pass`

## 四类切分 × 文档档位实测

### baseline（6 份文档，4713789 字节，最大单文档 786120 字节）

联合加速比 `1.5833x`；突发大块加速比 `2.0544x`；单模式最低 `1.2805x`；峰值 RSS `5172 KiB` / 上限 `53758 KiB`。

| 切分 | 块数 | 账目数 | 吞吐 MiB/s | 加速比 | p99 µs | p99/对照块均 | RSS KiB | 差异 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 逐字节 `byte` | 4713789 | 18240 | 144.68 | 1.280x | 0.127 | 0.000 | 4280 | 0 |
| 半标签中断 `half_label` | 285879 | 18240 | 163.88 | 1.450x | 0.533 | 0.000 | 4284 | 0 |
| 多字节字符中断 `utf8_break` | 56458 | 18240 | 198.52 | 1.757x | 1.299 | 0.000 | 4216 | 0 |
| 突发大块 `burst_large` | 13 | 18240 | 232.13 | 2.054x | 3503.376 | 0.567 | 5172 | 0 |

### triple（18 份文档，14139504 字节，最大单文档 786093 字节）

联合加速比 `1.3364x`；突发大块加速比 `1.6096x`；单模式最低 `1.0965x`；峰值 RSS `5120 KiB` / 上限 `53758 KiB`。

| 切分 | 块数 | 账目数 | 吞吐 MiB/s | 加速比 | p99 µs | p99/对照块均 | RSS KiB | 差异 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 逐字节 `byte` | 14139504 | 54681 | 144.07 | 1.097x | 0.143 | 0.000 | 4272 | 0 |
| 半标签中断 `half_label` | 856389 | 54681 | 177.63 | 1.352x | 0.541 | 0.000 | 4284 | 0 |
| 多字节字符中断 `utf8_break` | 169252 | 54681 | 182.43 | 1.389x | 1.284 | 0.000 | 4220 | 0 |
| 突发大块 `burst_large` | 41 | 54681 | 211.48 | 1.610x | 3033.542 | 0.565 | 5120 | 0 |

## 内存增幅

- `byte`：基线→三倍档峰值 RSS 增幅 `-0.187%`
- `half_label`：基线→三倍档峰值 RSS 增幅 `0.0%`
- `utf8_break`：基线→三倍档峰值 RSS 增幅 `0.095%`
- `burst_large`：基线→三倍档峰值 RSS 增幅 `-1.005%`
- 按各模式最大峰值比较：`-1.005%`（上限 15%）

## 吞吐—内存互换判定

- 契约速度（两档 `burst_large` 加速比的较小值）：`1.6096x`；名义目标 `1.5x`，硬下限 `1.3x`。
- 互换是否启用：`False`；适用 RSS 增幅上限 `15.0%`；实测最大增幅 `0.095%`，硬上限 25%。
- 准确性第 1–3 项不参与互换；四类切分对照和逐边界挂起均为零差异。

## 异常边界

- 异常套件：15 个场景，总差异 0，判定 PASS。
- 覆盖中途 EOF、末文档缺结束标记、连续零长度块、单块恰好整份文档、标记前缀截断。

## 复算入口

```bash
bash run_all.sh
# 或在已构建后：
python3 scripts/run_acceptance.py --repeat 7
```

逐模式原始对照报告位于 `build/acceptance/accounts/`，逐边界挂起报告位于 `build/acceptance/pending/`，C++ 原始基准位于 `build/acceptance/bench/`。
