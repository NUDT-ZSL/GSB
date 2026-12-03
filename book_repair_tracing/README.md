# 古籍书页特征影响追溯工具（BookTrace）

面向离线古籍修复站的固定种子合成样本，完成四类书页特征编码、梯度提升树 + 逻辑回归集成、
留出集评估、留一重训影响追溯、两版翻转归因、两两共现簇、SQLite 批次回读和书页诊断查询。

## 环境

本机已有 Python 3.14、NumPy 2.5、scikit-learn 1.9；SQLite 使用标准库 `sqlite3`。

如需创建独立虚拟环境：

```bash
cd book_repair_tracing
bash setup_env.sh
```

也可以直接使用已安装依赖的 Python：

```bash
python3 -m pip install -r requirements.txt
```

## 一键运行

```bash
cd book_repair_tracing
python3 run.py generate
python3 run.py run --verify
```

`run` 会在 `data/generated/` 写入固定种子样本和内嵌真值，在 `outputs/` 写出 CSV/JSON/Markdown，
并把影响清单、共现簇、翻转归因、留出预测和查询结论写入 `data/booktrace.db` 的一个新批次。

常用命令：

```bash
python3 run.py batches
python3 run.py query --page PAGE-WS-FLIP-001
python3 run.py query --page PAGE-WS-FLIP-001 --format json
python3 run.py show-batch BATCH_ID
python3 run.py verify
```

`query` 默认读取 SQLite 中最新批次；`show-batch` 可按批次回读排序、归因和完整诊断。
回读时会重新计算当前生成样本的版本指纹；若指纹与批次不一致，CLI 会明确标注该批次结论来自旧版本样本集。

## 固定合成案例

种子为 `20261204`，生成 85 页：

- 目标诊断页：`PAGE-WS-FLIP-001`，内嵌已知真值 `water_stain`。
- 构造单样本移除必翻转锚点：`TR-WATER-ANCHOR-001`，属于旧来源 `SRC-TR-TEX-WATER-OLD`，
  在 v1 训练集中；单独留一重训后，目标页从 `water_stain` 翻为 `normal`，且影响值排名第 1。
- v1 训练集 48 条；v2 训练集 54 条。v2 删除 6 条旧纹理样本（含锚点和 `SRC-TR-TEX-REVIEW`），
  新增 12 条纤维走向样本（含 `SRC-TR-FIB-NEW-BOUND` 的 4 个同纹理区间正常样本）。
- 留出集 19 页，由确定性的来源组整体分层分配得到，五类标签均出现。
- `data/generated/ground_truth.json` 与 `sample_influence_truth.csv` 内嵌目标标签、构造案例、
  设计影响真值和期望排序层级；`manifest.json` 记录产物 SHA-256。

当前校准结果（确定性运行）：

- v1 目标水渍概率约 `0.802`，预测 `water_stain`；锚点影响值约 `+0.787`，移除后预测 `normal`。
- v2 目标水渍概率约 `0.006`，预测 `normal`。
- 精确阶段分解：移除样本阶段约 `-0.789`，新增样本阶段约 `-0.008`，权重变化为 0，总和等于观测变化 `-0.796`。
- 自动验收 `python3 run.py verify` 全部通过。

## 方法与符号

- 特征：`texture_roughness`、`fiber_direction_deg`、`edge_damage_score`、`color_delta_e`。
- 编码：按固定物理范围做 5 档等宽分箱，生成 one-hot 列；用 `VarianceThreshold(threshold=0.0)`
  删除零方差列；仅构造 `texture bin × fiber bin` 的受限两两交叉列。
- 映射：`outputs/feature_mapping.json` 和 `feature_mapping.csv` 记录每个编码列到原始字段、
  分箱区间、交叉区间、方差和保留状态。
- 切分：按 `source_id` 整体分组，枚举来源组子集并最小化类别比例 L1 偏差、缺类惩罚和留出规模惩罚；
  目标来源强制留出，构造/增删关键来源保护在训练侧。
- 集成：`HistGradientBoostingClassifier` 与 `LogisticRegression`；权重在
  `w_gbdt ∈ [0.10, 0.90]`、步长 `0.05` 的网格上按留出集对数损失选择，并列时偏好接近 0.5。
- 影响值约定：
  `influence_delta = P(water | 全量版本) - P(water | 移除该样本后重训)`。
  正值表示该样本存在时抬高水渍概率；负值表示压低水渍概率。清单按 `abs(influence_delta)` 降序。
- 共现交互：
  `interaction = P(-i,-j) - P(-i) - P(-j) + P(full)`，
  `cooccurrence_score = abs(interaction)`。
  v1 cutoff=`0.005`、v2 cutoff=`0.0005`，按各版本概率尺度固定；超过阈值的边构成连通簇，
  并把这些组合标记为需谨慎同时移除；其中联合移除导致目标判定翻转或概率移动超过 0.10 的组合另标为关键。
- 翻转归因：先用共同样本集重训，将 v1→v2 概率变化精确拆为“移除样本阶段 / 集成权重重标定 /
  新增样本阶段”。样本级表保留原始 LOO 贡献，并按同组有符号 LOO 贡献比例把集体阶段效应分配到样本。

## 主要产物

- `data/generated/`：`book_pages.jsonl`、`book_pages.csv`、`ground_truth.json`、
  `sample_influence_truth.csv`、`manifest.json`。
- `outputs/feature_mapping.*`、`outputs/feature_matrix.csv`、`outputs/feature_matrix.npz`。
- `outputs/holdout_predictions_v1.csv`、`holdout_predictions_v2.csv`、`metrics_summary.json`、
  `ensemble_weights.json`。
- `outputs/influence_v1.csv/json`、`influence_v2.csv/json`。
- `outputs/cooccurrence_pairs_v1.csv`、`cooccurrence_clusters_v1.csv/json`、
  `cooccurrence_pairs_v2.csv`、`cooccurrence_clusters_v2.csv/json`。
- `outputs/flip_attribution.csv/json`。
- `outputs/diagnostic_PAGE-WS-FLIP-001.md/json`、`verification_report.json`、`latest_bundle.json`。
- `data/booktrace.db`：批次元数据、影响记录、留出预测、共现 pair/cluster、归因和查询结论。
- `outputs/batches/<batch_id>/bundle.json` 与 `diagnostic.md`：批次文件副本。

## 离线与可复现

所有随机过程使用固定种子；生成器不写入墙钟时间到样本文件。数据库批次时间戳仅用于审计和批次排序。
重复执行 `python3 run.py generate` 会得到相同样本文件；重复执行 `run` 会产生新的分析批次，
但同一代码和样本下的排序与归因保持一致。
