# 留出切分清单

- split_id: `307f606d5755c467dd2655379dc05f7a15f796fb21db677dcea7e780fcfbcf5c`
- dataset_sha256: `79c802d6c591bf95f541ad34fa8f321c53f4124d36b4016e1c8ec9b460ca9032`
- seed: `20261208`
- validation fraction: `0.3`
- train total: `569`
- validation total: `151`

## 池与类别计数

| split | pool | galaxy | globular_cluster | planetary_nebula | total |
|---|---:|---:|---:|---:|---:|
| train | disagreement | 161 | 102 | 48 | 311 |
| train | consistent | 22 | 90 | 146 | 258 |
| validation | disagreement | 37 | 30 | 26 | 93 |
| validation | consistent | 10 | 22 | 26 | 58 |

## 留出分歧样本的易混类别对覆盖

| pair | validation disagreement count |
|---|---:|
| 星系 / 球状星团 | 20 |
| 星系 / 行星状星云 | 22 |
| 球状星团 / 行星状星云 | 20 |
