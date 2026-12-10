# Subtitle Gate Acceptance

Generated (UTC): 2026-12-09T20:38:02.145972Z
Overall: **PASS** (109/109 checks)

- reference diffs: `0`
- premature/replacement screens: `0`
- cancellation/cross-event violations: `0`
- minimum ledger readback ratio: `1.000000`

## Performance

| Case | MB/s | external MB/s | p95 ms | max ms | RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| subtitle_perf/byte | 15.544 | 11.798 | 0.000024 | 0.298170 | 79852 |
| subtitle_perf/start-mid | 63.937 | 59.358 | 0.016466 | 0.512894 | 6576 |
| subtitle_perf/utf8-mid | 47.541 | 33.236 | 0.000024 | 1.536290 | 35060 |
| subtitle_perf/burst | 62.468 | 59.407 | 1.086340 | 19.906000 | 8196 |

## Memory

```json
{
  "block_matrix_min_throughput_mb_s": 16.9689,
  "block_matrix_drop_ratio": -0.09166178807393166,
  "rss_kb": {
    "text-base": 4692,
    "text-4x": 4708,
    "block-2k": 4676,
    "block-16k": 4720
  },
  "text_4x_ratio": 1.0034100596760442,
  "block_8x_ratio": 1.009409751924722,
  "cap_mib": 160
}
```

## Failed Checks

None
