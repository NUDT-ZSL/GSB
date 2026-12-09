# 瓦片校验内核验收报告

总体结论：**PASS**

## 判定项

- 独立参考零差异：PASS（差异块数 0）
- 新周期适配判定：PASS（`C2026W50` 12 个探针块，显式 `adapt` 账目与参考零差异）
- 性能合同：PASS（聚合加速 14.56×，要求 ≥3.0×）
- P95 尾延迟：PASS（kernel P95 / baseline median = 0.073，允许上限 1.60）
- 内存合同：PASS（主批次 RSS 比 0.231 ≤1.5；128→512 增长 1.005 ≤1.3）
- 两次耗时波动：PASS（前两次墙钟相对差 0.058 ≤0.15）
- ASan/UBSan：PASS（3 个场景）

## 关键观测

- 主批次：384 块、221,565,381 字节、12 线程、21 次外部进程重复。
- 内核聚合吞吐：3535.7 MiB/s；顺序基线：242.8 MiB/s。
- 内核 P95：63.78 ms；基线中位：872.08 ms。
- 峰值 RSS：内核主批次 4732 KiB，基线 20512 KiB；内存扩展内核 128/512 块分别 4692/4716 KiB。
- 重复账目 SHA256 一致：True；96 块四切分并集 384 块零差异。

## 证据文件

- `results/correctness-report.json`：全部清单、线程数、顺序/切分和字节级重复检查。
- `corpus/reference/*.jsonl`：独立 Python 参考结论。
- `results/kernel/*.jsonl`：内核逐块账目。
- `results/benchmark/benchmark.json`：逐次耗时、RSS、P95 与吞吐判定。
- `results/benchmark/memory.json`：主批次和 128→512 内存测量。
- `results/benchmark/stability.json`：连续批次波动。
- `results/sanitizer-report.json` 与 `results/asan-*.stderr`：ASan/UBSan 结果。
- `results/run-observations.jsonl`：逐批固定大小运行观测。
