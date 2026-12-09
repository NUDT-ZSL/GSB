# 验收实测报告

总体结论：通过

## 门槛

- PASS r1/r2 zero fragment and special-sample differences — fragment_diff=0, special_order=0, special_attribution=0, batches=3615
- PASS r3 throughput >= 2.0x naive median batch throughput — fast=171050.1 ev/s, naive=59515.2 ev/s
- PASS r4 p95 <= 2.0x median and max <= 5.0x median — p95/med=1.224, max/med=4.251
- PASS r5 peak RSS <= 192 MiB — 12k-call RSS=5764 KiB; single 4x batch RSS=50836 KiB (49.6 MiB)
- PASS r5 4x scale RSS growth <= 1.8x — 3000 calls=5816 KiB, 12000 calls=5764 KiB, growth=0.991x; single 4x batch=50836 KiB
- PASS r6 repeated fixed batch byte/field consistency and 3000-call probe — repeat3000_mismatches=0, deterministic=True, ledger_readback_mismatches=0
- PASS r7 rev40 correctness and throughput drop <= 45% — rev40 throughput drop=21.9%, batches=300
- PASS r7 maxrun64 correctness and throughput drop <= 45% — maxrun throughput drop=-5.1%, batches=300

## 性能中位值

- Fast median latency: 4.1063 ms
- Naive median latency: 11.7884 ms
- Throughput ratio: 2.874x
- Fast p95/median: 1.224; max/median: 4.251
- Rev40 throughput drop: 21.91%
- MaxRun64 throughput drop: -5.11%

## 内存

- 3000-call baseline RSS: 5816 KiB
- 12000-call 4x total-scale RSS: 5764 KiB (5.6 MiB)
- Continuous-call growth: 0.991x
- Single 4x event batch RSS: 50836 KiB
