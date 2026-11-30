# 离线分子性质筛选流水线（molscreen）

本项目在 Linux/WSL Ubuntu 上离线完成：

1. SMILES 去盐、电荷中和、芳香化统一、规范互变异构体选择；
2. RDKit 描述符 + Morgan 图指纹特征计算与缺失/越界检查；
3. 自助岭回归集成训练、验证/留出评估、模型参数持久化；
4. 批量预测、集成方差 + OOB 残差不确定性、适用域/高风险标记；
5. 预测值减不确定性惩罚的综合排序、阈值与合成名额筛选；
6. 使用已保存模型的独立人工校验，报告 RMSE/MAE/R²、逐分子误差和 Top-K 命中率；
7. 业务错误码、可追溯 JSON/文本报告和数据指纹。

## 环境与安装

```bash
cd /path/to/project
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

`numpy` 与 `rdkit` 即可运行完整流程；模型使用 NumPy 实现，不依赖 scikit-learn。

## 一键验收

```bash
python3 -m molscreen demo \
  --data-dir data \
  --output runs/demo \
  --threshold 5.5 \
  --top-k 8 \
  --activity-threshold 6.0
```

输出：

```text
runs/demo/screen/
  report.json              结构化筛选报告
  report.txt               可读筛选报告
  model.json               模型参数、标准化统计量、适用域参数
  normalization_log.csv/.json
  features.csv             每个候选的完整特征向量
  predictions.csv          预测值、不确定性、高风险标记
  ranking.csv              综合排序及入选/排除原因
runs/demo/validation/
  validation_report.json   独立校验报告
  validation_report.txt
  predictions.csv          逐分子预测与真实值、绝对误差
```

## 分步运行

### 训练、预测与筛选

```bash
python3 -m molscreen screen \
  --candidates data/candidate_library.csv \
  --labels data/labeled_set.csv \
  --output runs/screen \
  --threshold 5.5 \
  --top-k 8 \
  --direction higher_is_better \
  --uncertainty-penalty 1.0 \
  --target-name activity_pIC50
```

关键参数：

- `--threshold`：原始预测值的入选阈值；高优目标要求预测值 `>= threshold`，低优目标要求 `<= threshold`。
- `--top-k`：最多入选分子数；规范化重复结构不会重复占用名额。
- `--uncertainty-penalty`：综合分 `priority_score = 方向化预测值 - penalty × uncertainty` 中的惩罚系数。
- `--exclude-high-risk`：默认只标记高风险并扣分；加此参数后硬性排除超出适用域的候选。
- `--ood-z-threshold`：连续描述符标准化 z 分数的偏离阈值，默认 3。
- `--no-tautomer`：关闭规范互变异构体选择，用于对照实验。
- `--train-seed`：仅控制训练集自助采样；独立校验命令没有随机种子参数。

### 独立校验

```bash
python3 -m molscreen validate \
  --model runs/screen/model.json \
  --dataset data/validation_library.csv \
  --output runs/validation \
  --top-k 6 \
  --activity-threshold 6.0
```

校验仅加载模型并执行确定性预测，不重新训练，也不使用训练时的随机种子。
若数据含 `active/is_active/high_activity` 列，则优先使用该真实高活性标签；
否则用 `--activity-threshold`，再缺省时使用真实活性的上四分位（高优）或下四分位（低优）。

`ranking_hit_rate = Top-K 命中的真实高活性分子数 / 真实高活性分子总数`（召回率）；
报告同时给出 `precision_at_k`、`recall_at_k` 和 Spearman 相关。

## 输入格式

支持 CSV、TSV、JSON、JSONL 和 `.smi`。CSV/JSON 推荐字段：

| 含义 | 推荐列名 | 可识别别名 |
| --- | --- | --- |
| 唯一编号 | `id` | `candidate_id`, `molecule_id`, `compound_id`, `name` |
| 结构 | `smiles` | `SMILES`, `canonical_smiles`, `structure` |
| 目标值 | `target` / `activity` | `activity_pIC50`, `pIC50`, `y`, `value` |
| 划分 | `split` | `train` / `validation` / `holdout` 及其常见别名 |
| 真实高活性 | `active` | `is_active`, `high_activity`（可选） |

`labeled_set.csv` 应含 `split`；若完全没有 `split` 列，流水线会用规范化 SMILES 的
SHA-256 做确定性划分。若个别行缺失 `split` 或出现非法值，会返回
`E_MISSING_SPLIT` / `E_INVALID_SPLIT`，不会静默猜测。

## 规范化规则

固定顺序：RDKit 解析 → Cleanup → 选择最大有机片段（去盐） → 去显式氢 →
Uncharger 电荷中和 → Normalizer → 规范互变异构体 → 再次 Cleanup/Uncharger →
RDKit 芳香化与立体化学规范化 → 规范 SMILES。

日志逐条记录：

- 原 SMILES、规范 SMILES、成功/跳过；
- 移除片段及数量、电荷中和、Normalizer、互变异构体是否改变结构；
- 解析或规范化错误码、残余形式电荷、重原子数；
- 后续特征阶段状态与错误码。

单条非法结构只跳过并记录错误，不中断整批；若所有候选都无效，流程返回业务错误。

## 特征

至少包含业务要求的：

`molecular_weight`, `logp`, `hbd`, `hba`, `rotatable_bonds`, `tpsa`, `ring_count`。

另含芳香/脂肪/饱和环、杂环数、重原子数、杂原子数、FractionCSp3、LabuteASA、
BertzCT、Chi0/Chi1、Kappa1/2、EState、BalabanJ，以及 64 位 radius=2 Morgan 图指纹。

每个候选输出 87 维特征向量，并附带：

- `missing_features`：NaN/无穷特征；
- `out_of_range_features`：越界描述符；
- `W_FEATURE_OUT_OF_RANGE` / `E_NONFINITE_FEATURE` /
  `E_MOLECULAR_WEIGHT_OUT_OF_RANGE` 等诊断码。

默认合理分子量范围为 `10–2000 Da`，可由 `--min-mw/--max-mw` 调整。

## 模型、不确定性与排序

- 训练：对训练划分做固定种子的 bootstrap，拟合多个标准化岭回归成员。
- 持久化：`model.json` 保存全局/成员标准化均值与尺度、系数、截距、OOB 残差、
  适用域参数和训练元数据。
- 不确定性：`sqrt(集成预测方差 + OOB 残差方差)`，并输出 90% 近似预测区间。
- 高风险：连续描述符的 `max_abs_z` 超过阈值，或 RMS novelty score 超过训练 P99；
  Morgan 稀疏位不参与该判定，避免把正常新骨架误判为异常。
- 排序：默认高优，`priority_score = prediction - penalty × uncertainty`；
  低优时对预测值取负。先按综合分排序，再检查阈值和名额。

每个候选均输出 `decision`、`decision_code`、`decision_reason`：
`SELECTED`、`BELOW_THRESHOLD`、`OUTSIDE_TOP_K`、`DUPLICATE_CANONICAL`、
`HIGH_RISK_EXCLUDED`。

## 主要业务错误码

| 错误码 | 含义 |
| --- | --- |
| `E_EMPTY_FILE` | 文件不存在或不可用 |
| `E_EMPTY_CANDIDATE_LIBRARY` | 候选库为空 |
| `E_EMPTY_LABELED_SET` | 标注集为空 |
| `E_EMPTY_VALIDATION_LIBRARY` | 独立校验集为空 |
| `E_SCHEMA_INVALID` | 缺少 SMILES/目标列 |
| `E_INVALID_SMILES` / `E_EMPTY_SMILES` | 单条结构非法/为空，记录后跳过 |
| `E_NO_VALID_CANDIDATES` | 无候选通过结构或特征检查 |
| `E_MOLECULAR_WEIGHT_OUT_OF_RANGE` | 分子量越界 |
| `E_NONFINITE_FEATURE` | 特征含 NaN/无穷 |
| `E_INVALID_TARGET` / `E_MISSING_TARGET` | 目标值非法/缺失 |
| `E_INSUFFICIENT_TRAINING_DATA` | 有效训练样本少于 8 |
| `E_EXTREME_CLASS_IMBALANCE` | 二分类少数类低于 `--min-class-fraction` |
| `E_EMPTY_SPLIT` / `E_INVALID_SPLIT` / `E_MISSING_SPLIT` | 划分缺失或非法 |
| `E_FEATURE_SCHEMA_MISMATCH` | 模型特征定义与当前流水线不一致 |
| `E_MODEL_NOT_FOUND` / `E_MODEL_INVALID` | 模型缺失/损坏 |
| `E_THRESHOLD_INVALID` / `E_TOP_K_INVALID` | 阈值或名额参数非法 |

运行失败时仍会在输出目录写入 `report.json`、`error_report.json` 和
`error_report.txt`，包含错误码、处理建议与上下文，不会静默返回空结果。

## 演示数据与限制

`data/` 中数据是**合成演示数据**，不是真实湿实验测量：

- 60 个带显式划分的标注分子（40 train / 10 validation / 10 holdout）；
- 24 个独立人工构造校验分子；
- 45 条候选，包含盐、Kekulé/芳香重复、互变异构体、非法 SMILES、空 SMILES
  和超出分子量范围的条目。

目标值由固定的物化性质线性代理公式叠加确定性小扰动生成，仅用于验收
规范化、建模、误差、排序和可追溯报告逻辑。生产使用时必须替换为可靠实验标签，
并在外部独立集上重新评估适用域。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖规范化等价性、必需描述符/图编码、完整训练预测报告、重复结构去重、
独立校验确定性、空候选库、分子量越界、非有限特征和极端二分类不平衡。
