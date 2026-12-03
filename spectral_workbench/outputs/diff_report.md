# 固定种子重跑差异报告

- 运行 A 产物目录：`/home/liang/feedback/uid42a8691e-default-871/spectral_workbench/outputs/rerun_a`
- 运行 B 产物目录：`/home/liang/feedback/uid42a8691e-default-871/spectral_workbench/outputs/rerun_b`
- 对比清单文件：`anomalies.json`, `dataset_summary.json`, `feature_engineering.json`, `model_metrics.json`, `predictions.json`, `counterfactuals.json`, `attribution_list.json`, `run_summary.json`
- 差异位置总数：**0**
- 结论：两次运行输出清单逐字段一致 ✅

## 分文件结果

| 文件 | 状态 | 差异数 |
| --- | --- | --- |
| `anomalies.json` | 一致 | 0 |
| `dataset_summary.json` | 一致 | 0 |
| `feature_engineering.json` | 一致 | 0 |
| `model_metrics.json` | 一致 | 0 |
| `predictions.json` | 一致 | 0 |
| `counterfactuals.json` | 一致 | 0 |
| `attribution_list.json` | 一致 | 0 |
| `run_summary.json` | 一致 | 0 |

## 差异明细

所有对比文件在两次独立运行中逐字段相同（含预测概率、反事实改动、约束判定与评分）。
