# 固定种子重复运行差异清单

- 运行 A：`outputs/run_1.json`
- 运行 B：`outputs/run_2.json`
- 四项关键结果一致：`True`
- 关键差异数：`0`
- 忽略计时字段后的完整业务差异数：`0`

## 逐项核对

| 核对项 | 终端 | 是否一致 | 差异数 |
| --- | --- | --- | ---: |
| `layer_results` | `T00_READY` | 是 | 0 |
| `layer_results` | `T01_SILENT_CORRUPT` | 是 | 0 |
| `layer_results` | `T02_MULTI_GAP` | 是 | 0 |
| `layer_results` | `T03_ONE_GAP` | 是 | 0 |
| `layer_results` | `T04_MIXED_NO_ROLLBACK` | 是 | 0 |
| `first_failure` | `T00_READY` | 是 | 0 |
| `first_failure` | `T01_SILENT_CORRUPT` | 是 | 0 |
| `first_failure` | `T02_MULTI_GAP` | 是 | 0 |
| `first_failure` | `T03_ONE_GAP` | 是 | 0 |
| `first_failure` | `T04_MIXED_NO_ROLLBACK` | 是 | 0 |
| `rollback_candidate` | `T00_READY` | 是 | 0 |
| `rollback_candidate` | `T01_SILENT_CORRUPT` | 是 | 0 |
| `rollback_candidate` | `T02_MULTI_GAP` | 是 | 0 |
| `rollback_candidate` | `T03_ONE_GAP` | 是 | 0 |
| `rollback_candidate` | `T04_MIXED_NO_ROLLBACK` | 是 | 0 |
| `admission_verdict` | `T00_READY` | 是 | 0 |
| `admission_verdict` | `T01_SILENT_CORRUPT` | 是 | 0 |
| `admission_verdict` | `T02_MULTI_GAP` | 是 | 0 |
| `admission_verdict` | `T03_ONE_GAP` | 是 | 0 |
| `admission_verdict` | `T04_MIXED_NO_ROLLBACK` | 是 | 0 |

## 差异明细

无差异：逐层结果、首个失败层、回退候选与准入裁决逐项一致。
