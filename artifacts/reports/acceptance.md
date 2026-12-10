# Subtitle Gate Acceptance (Rebuilt)

Generated (UTC): 2026-12-10T04:55:43.259024Z
Overall: **PASS** (182/182 checks)

- reference diffs: `0`
- premature/replacement screens: `0`
- cancellation/cross-event violations: `0`
- minimum ledger readback ratio: `1.000000`

## Performance

| Case | MB/s | kernel MB/s | p95 ms | max ms | RSS KiB | Profile |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| subtitle_perf/byte | 16.256 | 16.256 | 0.000033 | 0.748 | 22320 | strict |
| subtitle_perf/start-mid | 43.657 | 43.657 | 0.029119 | 7.390 | 22320 | strict |
| subtitle_perf/utf8-mid | 40.733 | 40.733 | 0.000036 | 5.647 | 39852 | strict |
| subtitle_perf/burst | 45.722 | 45.722 | 2.146450 | 5.188 | 22320 | strict |

## Memory

```json
{
  "rss_kb": {
    "text-base": 5136,
    "text-4x": 5996,
    "block-2k": 5268,
    "block-16k": 5288
  },
  "text_4x_ratio": 1.1674454828660437,
  "block_8x_ratio": 1.0037965072133637,
  "cap_mib": 160
}
```

## Block Matrix

```json
{
  "cases": 45,
  "baseline_mb_s": 17.3559,
  "min_mb_s": 15.6445,
  "drop_ratio": 0.09860623764829238,
  "diff_total": 0,
  "pass": true
}
```

## Failed Checks

None
