# GSB 航道管制归属复核 — 验收报告

生成时间 (UTC): 2026-12-10T05:51:18Z
总体结论: **PASS** （19/19 项检查通过）

| 检查 | 分组 | 结果 | 明细 |
| --- | --- | --- | --- |
| `selftest` | core | PASS | [selftest] ALL PASS (0 failures) |
| `correct:std` | correctness | PASS | compared=7714 diffs=0 ref_run=0.5s |
| `invariance:cuts` | cut-invariance | PASS | {"cut-grid-coarse": 0, "cut-grid-fine": 0, "cut-strips-5": 0} |
| `trace:evidence-std` | traceability | PASS | review_points=1367 edges_checked=2750 violations=0 |
| `correct:adverse` | correctness | PASS | compared=108252 diffs=0 ref_run=-1.0s |
| `trace:evidence-adverse` | traceability | PASS | review_points=77864 edges_checked=287808 violations=0 |
| `correct:rev-base` | revision | PASS | compared=6191 diffs=0 |
| `correct:rev-r1` | revision | PASS | compared=6191 diffs=0 |
| `correct:rev-r2` | revision | PASS | compared=6191 diffs=0 |
| `correct:rev-r3` | revision | PASS | compared=6191 diffs=0 |
| `rev:impact-command` | revision | PASS |  |
| `rev:impact-RB-001` | revision | PASS | regions=[501, 507] sheets=3 changed=91 unexplained=0 |
| `rev:impact-RB-002` | revision | PASS | regions=[502, 503] sheets=6 changed=310 unexplained=0 |
| `rev:impact-RB-003` | revision | PASS | regions=[504, 508] sheets=5 changed=289 unexplained=0 |
| `correct:perf-sample` | scale-oracle | PASS | compared=20000 diffs=0 |
| `correct:adverseperf-sample` | scale-oracle | PASS | compared=20000 diffs=0 |
| `perf:baseline-continuous` | performance | PASS | bps=14.70 p95=77.7ms max=101.7ms rss=23MiB primary=True relaxed=True |
| `mem:scale-4x` | memory | PASS | rss_base=23MiB rss_4x=23MiB growth=0.00x ratio=1.00x |
| `perf:adverse-tier` | performance | PASS | regular_bps=13.98 adverse_bps=10.89 drop=22.11% p95=105.4ms max=132.9ms rss=36MiB |

阈值口径见 `docs/SPEC.md` 第 7 节；原始指标见 `reports/perf/`。
