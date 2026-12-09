# Matrix Summary

| Case | Pass | Base p99 ms | Fix p99 ms | Fix max ms | Base QPS | Fix QPS | QPS ratio | Base CPU % | Fix CPU % | CPU ratio | Reset | Interrupt | Mismatch |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S0-default-c32-r05 | True | 704.5213 | 0.8094 | 2.0799 | 191.34 | 184.39 | 0.9637 | 11.624 | 10.968 | 0.9436 | 0 | 0 | 0 |
| S1-duration300-c16-r02 | False | 205.7903 | 0.6902 | 7.985 | 468.88 | 481.36 | 1.0266 | 6.594 | 11.317 | 1.7163 | 0 | 0 | 0 |
| S2-duration240-c64-r10 | True | 2025.8832 | 0.7067 | 14.2273 | 87.17 | 90.9 | 1.0428 | 9.811 | 9.035 | 0.9209 | 0 | 0 | 0 |
| S3-duration360-c48-r20 | True | 2916.6201 | 0.891 | 2.4674 | 36.2 | 39.54 | 1.0923 | 9.248 | 10.024 | 1.0839 | 0 | 0 | 0 |

Limits: fixed query p99 <= 200 ms; max <= 800 ms; fixed QPS >= 90% baseline; machine CPU <= 130% baseline; reset/interrupt/mismatch = 0.
