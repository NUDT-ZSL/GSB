# 庭审速记流式解析内核验收报告

- 生成时间：2026-12-09T18:58:03.980695+00:00
- 总体结论：**通过**
- 编译器：g++ (Ubuntu 15.2.0-16ubuntu1) 15.2.0
- 平台：Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43 (x86_64)

## 检查项

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| `build` | PASS | C++17 zero-dependency build and self-test |
| `corpus-generation` | PASS | deterministic edge/capacity/scale corpus |
| `edge-four-cuts` | PASS | edge values/verdicts/positions match whole-read reference |
| `edge-resend-list` | PASS | edge resend intervals/categories match reference |
| `truncated-boundaries` | PASS | unclosed escape/number/UTF-8 produce exact resend ranges |
| `cap-and-audit` | PASS | 20/1000 resend earliest retention and 50/1000 audit ring |
| `repeat-two-block-configs` | PASS | two block sizes yield identical field sequence and records |
| `full-50-four-cuts` | PASS | 1.2M fields per cut match whole-read reference with zero diff |
| `performance-50` | PASS | all cuts >=25 MiB/s; p95 <=12ms; max <=60ms |
| `memory-scale` | PASS | 50 MiB RSS <=256 MiB and 150/50 growth <=1.4x |

## 关键性能与资源

| 切分 | 吞吐 MiB/s | 吞吐 MB/s(十进制) | p95 上界 ms | 最大 ms |
| --- | ---: | ---: | ---: | ---: |
| `byte` | 98.02 | 102.78 | 0.001 | 0.330 |
| `escape_mid` | 119.42 | 125.22 | 0.021 | 0.326 |
| `utf8_mid` | 121.84 | 127.76 | 0.001 | 0.312 |
| `burst` | 149.36 | 156.61 | 5.976 | 6.589 |

- 50 MiB 峰值 RSS：7.09 MiB
- 150 MiB 峰值 RSS：8.53 MiB
- 内存增幅：1.203x（上限 1.40x）

- 重发清单：20 条（上限 20），保留对象 1..20
- 审计环：50 条（上限 50），序号 2951..3000

机器可读完整证据：`reports/acceptance.json`。
逐字段产物与比较报告位于 `build/acceptance/`。
