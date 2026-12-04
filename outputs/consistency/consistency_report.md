# 固定种子重跑一致性核对报告

- 种子：`20261204`
- 运行 A：`outputs/consistency/runs/run_a`
- 运行 B：`outputs/consistency/runs/run_b`
- 结论：**完全一致 ✅**

## 逐项比对

| 比对维度 | 结果 | A 数量 | B 数量 | 说明 |
| --- | --- | --- | --- | --- |
| `candidate_ids` | 一致 | 722 | 722 |  |
| `decisions` | 一致 | 722 | 722 |  |
| `rejection_reasons` | 一致 | 722 | 722 |  |
| `pair_relations` | 一致 | 106 | 106 |  |
| `artifact_hashes` | 一致 | 60 | 60 | 字节不一致文件 0 个 |

## 差异来源

- 未发现差异来源：固定种子下候选标识、裁决、拒绝理由与配对关系逐项完全一致。
