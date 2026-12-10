# Subtitle Gate Acceptance

Generated (UTC): 2026-12-09T20:26:16.236788Z
Overall: **PASS** (133/133 checks)

- reference diffs: `0`
- premature/replacement screens: `0`
- cancellation/cross-event violations: `0`
- minimum ledger readback ratio: `1.000000`

## Performance

| Case | MB/s | external MB/s | p95 ms | max ms | RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| subtitle_perf/byte | 16.619 | 13.214 | 0.000021 | 0.384838 | 79832 |
| subtitle_perf/start-mid | 68.065 | 63.969 | 0.015558 | 0.315748 | 6584 |
| subtitle_perf/utf8-mid | 49.112 | 34.504 | 0.000023 | 0.204674 | 35048 |
| subtitle_perf/burst | 49.567 | 45.925 | 1.265150 | 24.104200 | 8204 |

## Memory

```json
{
  "block_matrix_min_throughput_mb_s": 16.4989,
  "block_matrix_drop_ratio": 0.007244589122285539,
  "rss_kb": {
    "text-base": 4696,
    "text-4x": 4704,
    "block-2k": 4700,
    "block-16k": 4732
  },
  "text_4x_ratio": 1.0017035775127767,
  "block_8x_ratio": 1.0068085106382978,
  "cap_mib": 160
}
```

## Failed Checks

None
