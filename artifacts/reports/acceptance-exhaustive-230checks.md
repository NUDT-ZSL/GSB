# Subtitle Gate Acceptance

Generated (UTC): 2026-12-09T20:19:11.402916Z
Overall: **PASS** (230/230 checks)

- reference diffs: `0`
- premature/replacement screens: `0`
- cancellation/cross-event violations: `0`
- minimum ledger readback ratio: `1.000000`

## Performance

| Case | MB/s | external MB/s | p95 ms | max ms | RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| subtitle_perf/byte | 17.430 | 13.889 | 0.000021 | 0.692420 | 79848 |
| subtitle_perf/start-mid | 66.627 | 65.213 | 0.015554 | 0.539813 | 6580 |
| subtitle_perf/utf8-mid | 47.183 | 33.567 | 0.000024 | 0.202173 | 35048 |
| subtitle_perf/burst | 61.275 | 60.267 | 1.136640 | 18.198300 | 8188 |

## Memory

```json
{
  "block_matrix_min_throughput_mb_s": 17.0462,
  "block_matrix_drop_ratio": 0.02204756031094918,
  "rss_kb": {
    "text-base": 4732,
    "text-4x": 4720,
    "block-2k": 4700,
    "block-16k": 4752
  },
  "text_4x_ratio": 0.9974640743871513,
  "block_8x_ratio": 1.011063829787234,
  "cap_mib": 160
}
```

## Failed Checks

None
