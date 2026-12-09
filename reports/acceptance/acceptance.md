# GSB Ledger Acceptance Report

Generated (UTC): 2026-12-09T11:27:12Z
Overall: **PASS** (checks 75/75 passed, diff items 0)

## Thresholds

- byte throughput >= 8.0 MiB/s
- adverse cut p95 <= 30.0 ms, max <= 120.0 ms
- peak RSS <= 2.0x input bytes; scaled growth/base <= 1.5

## Checks

| Check | Result | Detail |
| --- | --- | --- |
| `environment` | PASS | python=3.14.4 platform=Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43 binary=/home/liang/feedback/uid42a8691e-default-1224/target/release/gsb-ledger exists=True |
| `consistency:standard:whole` | PASS | records=360000 decision_diffs=0 account_diffs=0 throughput=33.333MiB/s p95ms=822.415759 maxms=822.415759 rss_kb=55544 |
| `consistency:standard:byte` | PASS | records=360000 decision_diffs=0 account_diffs=0 throughput=12.496MiB/s p95ms=0.0 maxms=0.0 rss_kb=18792 |
| `consistency:standard:half` | PASS | records=360000 decision_diffs=0 account_diffs=0 throughput=56.055MiB/s p95ms=0.001337 maxms=3.976228 rss_kb=73740 |
| `consistency:standard:middle` | PASS | records=360000 decision_diffs=0 account_diffs=0 throughput=57.113MiB/s p95ms=0.00155 maxms=6.274849 rss_kb=73688 |
| `consistency:standard:weight` | PASS | records=360000 decision_diffs=0 account_diffs=0 throughput=54.520MiB/s p95ms=0.001774 maxms=6.460375 rss_kb=73600 |
| `consistency:standard:burst` | PASS | records=360000 decision_diffs=0 account_diffs=0 throughput=71.924MiB/s p95ms=88.869174 maxms=88.869174 rss_kb=58628 |
| `snapshot:standard` | PASS | mismatches=0 examples=[] |
| `consistency:adverse:whole` | PASS | records=24000 decision_diffs=0 account_diffs=0 throughput=135.345MiB/s p95ms=27.534461 maxms=27.534461 rss_kb=11072 |
| `consistency:adverse:byte` | PASS | records=24000 decision_diffs=0 account_diffs=0 throughput=19.522MiB/s p95ms=0.0 maxms=0.0 rss_kb=7968 |
| `consistency:adverse:half` | PASS | records=24000 decision_diffs=0 account_diffs=0 throughput=110.523MiB/s p95ms=0.001054 maxms=0.939327 rss_kb=12276 |
| `consistency:adverse:middle` | PASS | records=24000 decision_diffs=0 account_diffs=0 throughput=111.116MiB/s p95ms=0.001089 maxms=1.335304 rss_kb=12300 |
| `consistency:adverse:weight` | PASS | records=24000 decision_diffs=0 account_diffs=0 throughput=110.249MiB/s p95ms=0.001061 maxms=1.08685 rss_kb=12240 |
| `consistency:adverse:burst` | PASS | records=24000 decision_diffs=0 account_diffs=0 throughput=137.620MiB/s p95ms=13.411563 maxms=13.411563 rss_kb=11536 |
| `snapshot:adverse` | PASS | mismatches=0 examples=[] |
| `consistency:memory-base:whole` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=90.346MiB/s p95ms=106.565488 maxms=106.565488 rss_kb=13836 |
| `consistency:memory-base:byte` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=17.698MiB/s p95ms=0.0 maxms=0.0 rss_kb=4032 |
| `consistency:memory-base:half` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=61.834MiB/s p95ms=0.000949 maxms=3.571565 rss_kb=19804 |
| `consistency:memory-base:middle` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=74.119MiB/s p95ms=0.000932 maxms=0.908724 rss_kb=19748 |
| `consistency:memory-base:weight` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=68.105MiB/s p95ms=0.000979 maxms=0.477696 rss_kb=19800 |
| `consistency:memory-base:burst` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=90.061MiB/s p95ms=35.986869 maxms=35.986869 rss_kb=14412 |
| `consistency:memory-scaled:whole` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=90.867MiB/s p95ms=112.400363 maxms=112.400363 rss_kb=17328 |
| `consistency:memory-scaled:byte` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=18.153MiB/s p95ms=0.0 maxms=0.0 rss_kb=7660 |
| `consistency:memory-scaled:half` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=67.044MiB/s p95ms=0.00107 maxms=0.876527 rss_kb=25444 |
| `consistency:memory-scaled:middle` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=60.825MiB/s p95ms=0.001418 maxms=1.075397 rss_kb=25460 |
| `consistency:memory-scaled:weight` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=64.379MiB/s p95ms=0.001224 maxms=1.100377 rss_kb=25440 |
| `consistency:memory-scaled:burst` | PASS | records=120000 decision_diffs=0 account_diffs=0 throughput=76.358MiB/s p95ms=38.555262 maxms=38.555262 rss_kb=19164 |
| `consistency:empty:whole` | PASS | records=0 decision_diffs=0 account_diffs=0 throughput=0.000MiB/s p95ms=0.000192 maxms=0.000192 rss_kb=2560 |
| `consistency:empty:byte` | PASS | records=0 decision_diffs=0 account_diffs=0 throughput=0.000MiB/s p95ms=0.0 maxms=0.0 rss_kb=2536 |
| `consistency:empty:half` | PASS | records=0 decision_diffs=0 account_diffs=0 throughput=0.000MiB/s p95ms=0.0 maxms=0.0 rss_kb=2556 |
| `consistency:empty:middle` | PASS | records=0 decision_diffs=0 account_diffs=0 throughput=0.000MiB/s p95ms=0.0 maxms=0.0 rss_kb=2556 |
| `consistency:empty:weight` | PASS | records=0 decision_diffs=0 account_diffs=0 throughput=0.000MiB/s p95ms=0.0 maxms=0.0 rss_kb=2528 |
| `consistency:empty:burst` | PASS | records=0 decision_diffs=0 account_diffs=0 throughput=0.000MiB/s p95ms=0.0 maxms=0.0 rss_kb=2560 |
| `consistency:single:whole` | PASS | records=1 decision_diffs=0 account_diffs=0 throughput=2.364MiB/s p95ms=0.010338 maxms=0.010338 rss_kb=2548 |
| `consistency:single:byte` | PASS | records=1 decision_diffs=0 account_diffs=0 throughput=1.202MiB/s p95ms=0.0 maxms=0.0 rss_kb=2568 |
| `consistency:single:half` | PASS | records=1 decision_diffs=0 account_diffs=0 throughput=2.045MiB/s p95ms=0.00711 maxms=0.00711 rss_kb=2564 |
| `consistency:single:middle` | PASS | records=1 decision_diffs=0 account_diffs=0 throughput=2.435MiB/s p95ms=0.006913 maxms=0.006913 rss_kb=2556 |
| `consistency:single:weight` | PASS | records=1 decision_diffs=0 account_diffs=0 throughput=2.221MiB/s p95ms=0.009272 maxms=0.009272 rss_kb=2556 |
| `consistency:single:burst` | PASS | records=1 decision_diffs=0 account_diffs=0 throughput=1.552MiB/s p95ms=0.008521 maxms=0.008521 rss_kb=2564 |
| `consistency:all_duplicates:whole` | PASS | records=24 decision_diffs=0 account_diffs=0 throughput=28.686MiB/s p95ms=0.041711 maxms=0.041711 rss_kb=2576 |
| `consistency:all_duplicates:byte` | PASS | records=24 decision_diffs=0 account_diffs=0 throughput=10.724MiB/s p95ms=0.0 maxms=0.0 rss_kb=2564 |
| `consistency:all_duplicates:half` | PASS | records=24 decision_diffs=0 account_diffs=0 throughput=25.568MiB/s p95ms=0.002147 maxms=0.016142 rss_kb=2576 |
| `consistency:all_duplicates:middle` | PASS | records=24 decision_diffs=0 account_diffs=0 throughput=21.481MiB/s p95ms=0.006698 maxms=0.013709 rss_kb=2580 |
| `consistency:all_duplicates:weight` | PASS | records=24 decision_diffs=0 account_diffs=0 throughput=21.163MiB/s p95ms=0.002512 maxms=0.021867 rss_kb=2580 |
| `consistency:all_duplicates:burst` | PASS | records=24 decision_diffs=0 account_diffs=0 throughput=21.779MiB/s p95ms=0.056525 maxms=0.056525 rss_kb=2572 |
| `consistency:boundary:whole` | PASS | records=9 decision_diffs=0 account_diffs=0 throughput=9.524MiB/s p95ms=0.027907 maxms=0.027907 rss_kb=2564 |
| `consistency:boundary:byte` | PASS | records=9 decision_diffs=0 account_diffs=0 throughput=3.300MiB/s p95ms=0.0 maxms=0.0 rss_kb=2568 |
| `consistency:boundary:half` | PASS | records=9 decision_diffs=0 account_diffs=0 throughput=9.535MiB/s p95ms=0.008897 maxms=0.008897 rss_kb=2572 |
| `consistency:boundary:middle` | PASS | records=9 decision_diffs=0 account_diffs=0 throughput=10.233MiB/s p95ms=0.007372 maxms=0.007372 rss_kb=2572 |
| `consistency:boundary:weight` | PASS | records=9 decision_diffs=0 account_diffs=0 throughput=10.351MiB/s p95ms=0.007885 maxms=0.007885 rss_kb=2524 |
| `consistency:boundary:burst` | PASS | records=9 decision_diffs=0 account_diffs=0 throughput=9.927MiB/s p95ms=0.023823 maxms=0.023823 rss_kb=2572 |
| `consistency:layer_boundary:whole` | PASS | records=4 decision_diffs=0 account_diffs=0 throughput=3.715MiB/s p95ms=0.01421 maxms=0.01421 rss_kb=2560 |
| `consistency:layer_boundary:byte` | PASS | records=4 decision_diffs=0 account_diffs=0 throughput=2.585MiB/s p95ms=0.0 maxms=0.0 rss_kb=2560 |
| `consistency:layer_boundary:half` | PASS | records=4 decision_diffs=0 account_diffs=0 throughput=3.630MiB/s p95ms=0.008743 maxms=0.008743 rss_kb=2552 |
| `consistency:layer_boundary:middle` | PASS | records=4 decision_diffs=0 account_diffs=0 throughput=4.028MiB/s p95ms=0.007391 maxms=0.007391 rss_kb=2568 |
| `consistency:layer_boundary:weight` | PASS | records=4 decision_diffs=0 account_diffs=0 throughput=4.077MiB/s p95ms=0.00619 maxms=0.00619 rss_kb=2568 |
| `consistency:layer_boundary:burst` | PASS | records=4 decision_diffs=0 account_diffs=0 throughput=4.424MiB/s p95ms=0.012234 maxms=0.012234 rss_kb=2564 |
| `consistency:truncated:whole` | PASS | records=12001 decision_diffs=0 account_diffs=0 throughput=95.003MiB/s p95ms=12.053789 maxms=12.053789 rss_kb=4816 |
| `consistency:truncated:byte` | PASS | records=12001 decision_diffs=0 account_diffs=0 throughput=16.962MiB/s p95ms=0.0 maxms=0.0 rss_kb=4884 |
| `consistency:truncated:half` | PASS | records=12001 decision_diffs=0 account_diffs=0 throughput=68.519MiB/s p95ms=0.001056 maxms=0.475155 rss_kb=5640 |
| `consistency:truncated:middle` | PASS | records=12001 decision_diffs=0 account_diffs=0 throughput=66.685MiB/s p95ms=0.001225 maxms=0.3954 rss_kb=5580 |
| `consistency:truncated:weight` | PASS | records=12001 decision_diffs=0 account_diffs=0 throughput=58.993MiB/s p95ms=0.001689 maxms=0.390433 rss_kb=5644 |
| `consistency:truncated:burst` | PASS | records=12001 decision_diffs=0 account_diffs=0 throughput=101.626MiB/s p95ms=10.782767 maxms=10.782767 rss_kb=4828 |
| `snapshot:truncated` | PASS | mismatches=0 examples=[] |
| `perf:byte-throughput-standard` | PASS | measured=12.496205 MiB/s elapsed_ns=2947011708 |
| `perf:latency:middle` | PASS | p95=0.001089ms max=1.335304ms samples=48000 chunks=48000 |
| `perf:latency:weight` | PASS | p95=0.001061ms max=1.086850ms samples=48000 chunks=48000 |
| `perf:latency:burst-large-standard` | PASS | p95=88.869174ms max=88.869174ms |
| `mem:cap:memory-base` | PASS | rss=4032 KiB cap=21901.8 KiB ratio=0.368x |
| `mem:cap-fixed:memory-base` | PASS | rss=4040 KiB cap=21901.8 KiB ratio=0.369x |
| `mem:cap:memory-scaled` | PASS | rss=7660 KiB cap=21990.8 KiB ratio=0.697x |
| `mem:cap-fixed:memory-scaled` | PASS | rss=7664 KiB cap=21990.8 KiB ratio=0.697x |
| `mem:scale-ratio` | PASS | base=4032 KiB scaled=7660 KiB scaled/base=1.900 growth/base=0.900 (limit 1.5) |
| `diff-selftest` | PASS | diffs=2 fields=['block_position', 'byte_end', 'byte_start', 'corpus', 'direction', 'field', 'kernel_value', 'layer', 'layer_text', 'reference_value', 'sample', 'scheme', 'seq'] |
| `hygiene:accepted-set-size` | PASS | violations=0 runs=60 |
