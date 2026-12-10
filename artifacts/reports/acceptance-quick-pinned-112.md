# Subtitle Gate Acceptance (Rebuilt)

Generated (UTC): 2026-12-10T04:53:42.900592Z
Overall: **PASS** (112/112 checks)

- reference diffs: `0`
- premature/replacement screens: `0`
- cancellation/cross-event violations: `0`
- minimum ledger readback ratio: `1.000000`

## Performance

| Case | MB/s | kernel MB/s | p95 ms | max ms | RSS KiB | Profile |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| subtitle_perf/byte | 16.850 | 16.850 | 0.000024 | 3.103 | 22268 | strict |
| subtitle_perf/start-mid | 47.511 | 47.511 | 0.050032 | 5.909 | 22328 | strict |
| subtitle_perf/utf8-mid | 31.550 | 31.550 | 0.000044 | 7.718 | 39892 | strict |
| subtitle_perf/burst | 63.263 | 63.263 | 1.774290 | 4.444 | 22448 | strict |

## Memory

```json
{
  "rss_kb": {
    "text-base": 5128,
    "text-4x": 5952,
    "block-2k": 5124,
    "block-16k": 5136
  },
  "text_4x_ratio": 1.1606864274570983,
  "block_8x_ratio": 1.0023419203747073,
  "cap_mib": 160
}
```

## Block Matrix

```json
{
  "cases": 15,
  "baseline_mb_s": 15.5339,
  "min_mb_s": 15.5339,
  "drop_ratio": 0.0,
  "diff_total": 0,
  "pass": true
}
```

## Failed Checks

None
