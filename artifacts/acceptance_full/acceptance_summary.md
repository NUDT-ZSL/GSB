# Acceptance Summary

- Overall: **PASS**
- Runs: 16
- Aligned runs: 16
- Max checkpoint relative difference: `7.266e-10`
- Max 3x/1x timing ratio: `0.627`
- 3x peak RSS: `467.5 MiB`
- 3x/original peak RSS ratio: `1.383`
- Repeatability: `True`

## Checks

- `all_checkpoints_aligned`: `True`
- `all_window_accounting_aligned`: `True`
- `repeatability_passed`: `True`
- `three_x_memory_within_limits`: `True`
- `three_x_timing_within_1_3`: `True`

## Matrix

| scale | world | micro | window | aligned | diff windows | max param diff | time ratio | peak RSS MiB |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| original | 2 | 8 | 512 | True | 0 | 1.570e-11 | 0.679 | 338.1 |
| original | 2 | 8 | 2048 | True | 0 | 3.057e-11 | 0.616 | 266.9 |
| original | 2 | 32 | 512 | True | 0 | 1.114e-11 | 0.782 | 169.3 |
| original | 2 | 32 | 2048 | True | 0 | 2.478e-11 | 0.581 | 172.8 |
| original | 4 | 8 | 512 | True | 0 | 3.057e-11 | 0.448 | 292.9 |
| original | 4 | 8 | 2048 | True | 0 | 1.487e-11 | 0.413 | 290.2 |
| original | 4 | 32 | 512 | True | 0 | 7.739e-12 | 0.520 | 295.6 |
| original | 4 | 32 | 2048 | True | 0 | 7.952e-12 | 0.462 | 289.0 |
| three_x | 2 | 8 | 512 | True | 0 | 1.376e-10 | 0.526 | 462.1 |
| three_x | 2 | 8 | 2048 | True | 0 | 5.722e-10 | 0.519 | 448.9 |
| three_x | 2 | 32 | 512 | True | 0 | 3.545e-10 | 0.627 | 464.7 |
| three_x | 2 | 32 | 2048 | True | 0 | 3.081e-10 | 0.599 | 424.8 |
| three_x | 4 | 8 | 512 | True | 0 | 7.266e-10 | 0.314 | 466.9 |
| three_x | 4 | 8 | 2048 | True | 0 | 6.624e-10 | 0.304 | 424.3 |
| three_x | 4 | 32 | 512 | True | 0 | 4.203e-10 | 0.468 | 467.5 |
| three_x | 4 | 32 | 2048 | True | 0 | 3.471e-10 | 0.402 | 423.9 |
