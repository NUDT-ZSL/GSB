# 教育推荐位 CTR/CVR 负采样-校准-评估流水线

纯 Python 3 + NumPy 实现，存储仅用标准库 `sqlite3`。覆盖时间序列切分、分层负采样与先验还原、L2 逻辑回归、PAV 保序校准、分群 ECE、AUC/NDCG、三档阈值建议与增量快/慢两条更新路径。

## 目录结构

```
rec_pipeline/
  errors.py       业务错误码与错误收集器
  config.py       配置 (JSON 覆盖默认值)
  db.py           SQLite 表结构、写入/查询/元数据
  ingest.py       JSONL 载入、坏记录隔离
  split.py        时间序列三段切分与复用
  sampling.py     类目分层负采样 + 逆采样率先验还原
  model.py        NumPy IRLS 加权 L2 逻辑回归、CTR/CVR 训练
  calibrate.py    PAV 保序回归、Brier 对照、可靠性曲线
  metrics.py      ECE、Mann-Whitney AUC、NDCG@k
  drift.py        特征 PSI 与先验漂移检测
  thresholds.py   高/中/低三档阈值搜索
  pipeline.py     全量编排与工件持久化
  incremental.py  增量快速/全量重训路径
  sample_data.py  人工样本生成器 (含已知点击概率)
  cli.py          命令行入口
config/pipeline.json
scripts/          演示脚本与增量批次生成器
tests/acceptance_test.py  27 项验收断言
```

## 快速开始

```bash
python3 -m rec_pipeline.cli db-ping --db work/events.db
python3 -m rec_pipeline.cli generate --out work/sample.jsonl --n 1200 --inject-errors
python3 -m rec_pipeline.cli run \
  --log work/sample.jsonl --db work/events.db --out work/out \
  --config config/pipeline.json --batch-id batch-base
python3 tests/acceptance_test.py
bash scripts/run_demo.sh
```

## 关键设计与业务要求对照

1. **无泄漏切分** (`split.py`): 边界落在唯一时间戳之间，`max(训练 ts) < min(校准 ts) < min(评估 ts)`，同时间戳整体进入同一段；载入期隔离未来时间戳、重复 `request_id`、坏时间戳、缺失特征与坏标签，隔离清单入 `quarantine` 表并落盘 `quarantine.json`，切分边界持久化复用。
2. **分层负采样与先验还原** (`sampling.py`): 仅用训练段统计，按类目配置采样率，正样本全保留、负样本按 `r_c` 抽样并赋权 `1/r_c`。报告逐类目原始先验与重加权期望先验（严格相等）以及观测口径偏差。
3. **双概率模型** (`model.py`): IRLS 加权牛顿法实现 L2 逻辑回归。CTR 用负采样数据；CVR 仅取点击且转化观测完整的样本，点击到转化缺失 (`conv_observed=0`) 单独统计并在交付概率中标注。
4. **两段式校准** (`calibrate.py`): 原始 CTR 模型默认保留 case-control 采样先验（`prior_correction="none"`），因此系统性失校；独立校准集上的 PAV 负责单调校正。PAV 在拟合集上数学保证 Brier 不升高且输出严格单调；评估段输出逐样本 `calibration_comparison.json` 对照表与可靠性曲线。人工样本上独立评估集 Brier 稳定下降（多种子 10/10）。
5. **分群 ECE** (`metrics.py`): 用户新老、课程类目、推荐位三维度，每群输出样本量、ECE、校准曲线、训练/评估先验差异与漂移标记。
6. **排序指标与阈值**: Mann-Whitney AUC（同分 0.5）、按用户曝光列表的 NDCG@k（k 取配置）；`thresholds.py` 在网格上搜索满足占比区间且期望 CTR 高>中>低单调的双阈值。
7. **增量更新** (`incremental.py`): 模型/校准器/切分边界存于 `run_meta`。新数据落入训练/校准窗口，或 PSI/先验漂移超阈值 → 全量重训；否则模型冻结，仅重算受影响评估窗口的指标、分群报告与阈值（快速路径）。两条路径均输出决策依据与分阶段耗时到 `incremental_report.json`。
8. **错误码** (`errors.py`): 致命错误（空日志、整体缺列、配置非法等）抛 `PipelineError`，以错误码写 stderr 与错误 JSON；单条坏记录跳过并累计，最终在结果 JSON 的 `ingest.quarantined_this_batch` 汇总。

## 输出产物

- `result.json`: 全量结果（切分、采样先验核对、模型、Brier、AUC、NDCG、分群 ECE、阈值、漂移）
- `predictions_eval.jsonl`: 逐请求 CTR 原始/校准概率，可计算时附 CVR
- `calibration_comparison.json`: 评估段校准前后概率与标签对照表
- `quarantine.json`: 隔离清单（请求键、错误码、原因、原始记录）
- `incremental_report.json`: 增量路径、依据与耗时

## 关于「独立集 Brier」的统计说明

PAV 的 Brier 不升高保证严格成立于其拟合所用的校准集；在独立评估集上，仅当原始模型确实失校时期望下降。本项目通过保留负采样先验（推荐系统典型 case-control 偏差）构造真实失校，使 PAV 在独立评估集上也稳定改善 Brier；若原始模型已近似完美校准，任何后处理校准在独立集上都只会引入拟合噪声，这是统计必然而非实现缺陷。
