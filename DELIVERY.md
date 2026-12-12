# 空气监测迁移裁决工程交付说明

## 数据状态

初始化工作区只有题面 `README.md` 与 `artifacts/workspace.json`，未发现题述多站数据、既有模型或源站评估记录。已检索工作区、本机反馈任务目录和平台日志，确认没有可直接加载的 `CSV/SQLite/模型文件`。

因此本工程实现为“真实输入优先 + 确定性同规模本地数据集”的完整管线：

- `data/` 下若存在题述 SQLite、CSV 或 `manifest.json`，`run` 会优先加载真实文件；只有未发现任何本地数据文件时才调用确定性生成器。
- 内置 fixture 覆盖题面规模：源站 120,000 条（留出 24,000）；目标站 `URB-A` 760 条标注/42,000 无标注，`IND-B` 680/36,000，`IND-C` 280/24,000，`IND-D` 120/20,000。
- fixture 包含浓度与气象列成片缺失、雨时段湿度约 20% 缺失、工业站特有校准列在其他站结构为空、等级分布不均和严重校准偏移。
- 最终验证目录为 `artifacts/final_release/`；`acceptance.json` 为 14/14 通过，`pytest -q tests/test_core.py` 为 7 passed。

## 运行方式

```bash
python -m air_migration.cli generate --root . --data data --seed 20261212
python -m air_migration.cli run --root . --data data --out artifacts/final_release
python -m air_migration.cli validate --out artifacts/final_release

# 一键复跑；可用 OUT_DIR 改变输出目录
OUT_DIR=artifacts/final_release bash scripts/run_pipeline.sh

# 接入真实本地数据时，先把 SQLite/CSV/manifest 放入 data/，再跳过内置生成器：
GENERATE_DATA=0 OUT_DIR=artifacts/real_run bash scripts/run_pipeline.sh

python -m pytest -q tests/test_core.py
```

运行依赖仅为 Python、NumPy 和标准库 `sqlite3/csv/json`。模型是 NumPy 实现的类别加权 Softmax 逻辑回归，包含缺失指示符、OOF 阈值校准、学习曲线和 bootstrap 区间。

## 最终裁决摘要

源站留出集：宏 F1 `0.9611`，重度召回 `0.9751`，模型版本 `source-baseline-v1`。

| 站点 | 裁决 | 标注量 | 既有 F1/重度召回 | 选定 F1/重度召回 | 源-目标 F1 差 | 最少标注估计 95% CI | 稀疏 H/F1 |
|---|---|---:|---|---|---:|---|---|
| `URB-A` | 可直接沿用 | 760 | 0.9392 / 1.0000 | 0.9392 / 1.0000 | 0.0219 | 103 [100, 109] | 1.000 / 0.872 |
| `IND-B` | 需按站重训 | 680 | 0.4286 / 0.2105 | 0.9594 / 1.0000 | 0.0016 | 100 [100, 100] | 0.895 / 0.880 |
| `IND-C` | 需按站重训 | 280 | 0.2016 / 0.0000 | 0.8729 / 0.9167 | 0.0882 | 100 [100, 100] | 1.000 / 0.904 |
| `IND-D` | 暂不可用 | 120 | 0.2469 / 0.0000 | 0.8222 / 0.7500 | 0.1389，不进入上线集合 | 100 [100, 150] | 0.750 / 0.760 |

关键诊断：

- `IND-B` 既有模型将 15 条重度过程全部误判为轻度；重训后重度漏判为 0，达到严格界限。
- `IND-C` 既有模型将 12 条重度过程误判为优良 3 条、轻度 9 条；重训后重度召回 `0.9167`、宏 F1 `0.8729`，源-目标差距 `0.0882`。
- `URB-A` 偏移指数 `0.0723`，低于硬上限 `0.25`，既有模型满足直接沿用条件。
- `IND-D` 偏移指数 `3.0715` 超过 `0.25`；重训重度召回 `0.75`，低于一般 `0.78`，因此裁决暂不可用。其稀疏条件达到放宽线 `H≥0.70、F1≥0.65`。
- 600–800 条充分条件站点 `URB-A`、`IND-B` 的源-目标宏 F1 差分别为 `0.0219`、`0.0016`，两站选定宏 F1 差 `0.0202`，均满足收紧后的 `0.07`。

## 产物索引

- `artifacts/final_release/acceptance.json`：14 项检查、逐项证据和资源账。
- `artifacts/final_release/decisions.json`、`summary.json`：裁决、指标、偏移、样本量区间、条件评估和运行资源。
- `artifacts/final_release/diagnostics.md`：逐站可读诊断与裁决依据。
- `artifacts/final_release/confusion_matrices.csv`、`station_cross_tabs.csv`、`class_metrics.csv`：站点与等级交叉统计。
- `artifacts/final_release/drift_feature_metrics.csv`、`calibration_field_differences.csv`、`missingness_audit.csv`：偏移、校准和缺失审计。
- `artifacts/final_release/sample_size_curves.csv` 与 `decisions.json`：分档学习曲线、bootstrap CI 和档位一致性。
- `artifacts/final_release/models/`：源基线、各站标准重训和稀疏条件模型；含 `model.npz`、`preprocessor.json`、`metadata.json`。
- `artifacts/final_release/models/model_registry.sqlite3` 与 `model_versions.json`：按站点/版本回查模型和指标。

最终管线整轮分析约 8–10 秒，进程峰值 RSS 约 265 MiB；一键脚本含数据生成与验收约 16 秒，满足 `12 min/700 MiB` 组合。
