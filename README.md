# 陶器形态 NMF 分组与人工复核工具

同一探方（或同一批材料）内的陶器形态相近、层位关系可能不清。本工具把
形态测量表和地层共现计数矩阵整理成可复核的非负矩阵，使用乘法更新 NMF
得到低维表示，再对系数矩阵做确定性聚类，并把分组与人工类型、层位标签
交叉比对，输出需要人工复核的器物清单。

实现不依赖 scikit-learn；矩阵运算使用 NumPy，ANOVA 一致性统计使用
SciPy。

## 安装与运行

```bash
python3 -m pip install -r requirements.txt

# 1. 生成固定种子、含已知类型结构和缺失/异常注入的样例
python3 -m pottery_nmf generate --seed 20261207 --output-dir data/generated

# 2. 清洗、分解、聚类、交叉比对
python3 -m pottery_nmf run \
  --input-dir data/generated \
  --results-dir results \
  --run-id demo-seed20261207 \
  --ranks 2 3 4 5 6 \
  --cluster-range 2:6

# 3. 回看摘要、列出运行、对照两次运行
python3 -m pottery_nmf show --results-dir results --run-id demo-seed20261207
python3 -m pottery_nmf list-runs --results-dir results
python3 -m pottery_nmf compare --results-dir results --run-a RUN_A --run-b RUN_B
```

也可以用 `python3 -m pottery_nmf --help` 查看全部参数。`run` 默认会自动
读取 `results/latest_run.json` 并与上一次运行做对照；使用
`--no-auto-compare` 可关闭，使用 `--compare-to RUN_ID` 可指定基线。

## 输入格式

### `measurements.csv`

必需列：

`artifact_id, layer, manual_type, length, width, height, caliber, base_diameter`

- `artifact_id` 唯一。
- 缺失单元可为空、`NA`、`N/A`、`nan`、`None`、`null` 或 `.`。
- 其余测量值必须是可解析数值。负值或正无穷会进入质量报告，并在
  非负矩阵中做可追溯的零/物理上限调整。

### `cooccurrence.csv`

第一列为 `artifact_id`，其余每列为一个地层/层位的共现计数。列名可自定义；
计数必须非负且有限。器物行按 `measurements.csv` 的 `artifact_id` 对齐，
缺失器物行补零并记录在 `cooccurrence_alignment.json`，额外行忽略并记录。

### `labels.csv`（可选，推荐）

生成器会写出 `artifact_id, true_group, manual_type, true_layer,
recorded_layer, manual_type_source, profile_ambiguous, layer_uncertain`。
流水线只要求 `artifact_id` 与 `true_group`，用于在已知分组上核对 ARI；
没有该文件时仍可完成分析，只是不输出已知分组一致性指标。

## 数据清洗

默认物理量程（毫米）：

| 特征 | 最小值 | 最大值 |
|---|---:|---:|
| length | 0 | 500 |
| width | 0 | 420 |
| height | 0 | 520 |
| caliber | 0 | 360 |
| base_diameter | 0 | 260 |

异常判定同时使用三条规则：

1. 读数超出物理量程；
2. 与同层/同人工类型组中位数的相对偏差超过 `0.50`；
3. 同组稳健 z 分数超过 `3.50`（MAD 乘 `1.4826`，组内至少 4 个有效值
   时才启用）。

疑似异常保留原始正值进入对齐矩阵，不插补；负值/无穷值无法进入非负矩阵，
因此会在对齐矩阵中按可追溯规则调整，原始值仍保留在质量报告中。

缺失值优先用“同层 + 同人工类型”的非缺失、非异常读数中位数插补；有效
样本不足时依次回退到同人工类型、同层、全局中位数。每个插补单元都记录
`imputation_basis`、样本数和中位数。

质量输出：

- `input/preprocessing_quality.csv`：逐器物逐特征明细，含原始值、使用值、
  插补依据、异常原因、物理量程和判定阈值。
- `input/artifact_quality.csv`：逐器物汇总。
- `input/quality_thresholds.json`：本次运行实际使用的阈值。
- `input/feature_matrix.csv`：对齐后的非负形态矩阵。

## NMF 与数值保护

形态特征和共现计数先按列除以非零最大值（可选），再按列乘权重后拼接：

```text
joint = [shape_length, ..., strata_L1, ...]
```

默认形态块权重为 `1.0`，共现块权重为 `0.35`；每一列的原始尺度、块权重、
特征权重和最终有效权重都写入 `input/joint_column_weights.csv`。

每个秩独立初始化并迭代。初始因子在 `[0.1, 1.0]` 均匀分布，
随机种子为 `random_state + rank * 1009`。每轮严格先更新 `H` 再更新 `W`：

```text
H <- H * (W.T X) / max(W.T W H, denominator_floor)
W <- W * (X H.T) / max(W H H.T, denominator_floor)
```

默认 `denominator_floor = 1e-12`。迭代前会剔除全零特征列；若秩超过样本
数或（剔除后的）特征数，命令返回：

```json
{"status": "error", "code": "RANK_EXCEEDS_DIMENSION", "...": "..."}
```

如果任一因子出现 NaN/Inf，本轮回退到上一轮完整、可接受的 `W/H`，停止该
秩并在 `nmf/stability_events.csv` 和 `nmf/rank_XXX/rank_metadata.json`
记录秩、迭代轮次、触发因子和回退目标轮次。每轮误差是两个矩阵的绝对
Frobenius 误差及相对 Frobenius 误差：

```text
absolute = ||X - W H||_F
relative = absolute / ||X||_F
```

未显式指定 `--selected-rank` 时，默认在归一化对数相对误差曲线上寻找
Kneedle 拐点；若拐点判定不明确，则选误差高原内最小的秩。所有秩的完整
误差仍写入 `rank_curve.csv`，可用 `--selected-rank` 覆盖自动选择。

## 聚类和组解释

对选定秩的 `W` 行做 L2 归一化，并在 `k_min..k_max` 上尝试多个 KMeans
解（每个 k 使用固定种子的 10 次初始化，取惯性最小解）。自动选 k 时：

- 最大化平均轮廓系数；
- 自动选择排除最小簇少于 `ceil(0.05 * 器物数)` 的候选（显式
  `--selected-k` 不受此限制）；
- 同分取较小的 k；
- 簇编号按组内最小器物编号排序，重复运行顺序一致。

输出包括簇成员、每组形态均值、组内差异特征，以及全局 ANOVA
`F` 统计量、`p` 值、`eta^2` 排名。`--selected-rank` 和 `--selected-k`
可用于人工固定参数。

## 基分量解释

选定秩的 `H` 每一行是一个基分量。按特征载荷绝对值降序输出到：

- `components/component_feature_loadings.csv`：全部张成特征及载荷；
- `component_feature_rankings.json`：前若干主特征、形态特征子排名；
- `components/component_concentration.csv`：HHI、归一化 HHI、熵、
  有效特征数、top-1/top-3 载荷占比及“少数特征主导/中等集中/多特征
  均匀混合”标签。

## 交叉比对与复核清单

比较内容：

- 分组 × 人工类型混淆矩阵；
- 分组 × 记录层位混淆矩阵；
- 人工类型 × 记录层位混淆矩阵；
- 存在 `labels.csv` 时，分组 × 生成器真实类型混淆矩阵；
- 每个交叉表的调整兰德指数（ARI）和归一化互信息（NMI）。

系数置信度定义为每个器物在 `W` 行中的最大归一化分量占比：

```text
confidence_i = max_k W[i,k] / sum_j W[i,j]
```

默认阈值为 `0.50`。当器物所在簇的多数人工类型与记录人工类型不一致，
且系数置信度低于阈值时，进入 `review_list.csv`。清单的
`conflict_sources` 同时注明人工类型冲突、低系数置信度，以及（若存在）
层位多数标签冲突。

## 生成器

```bash
python3 -m pottery_nmf generate \
  --seed 314159 \
  --n-artifacts 72 \
  --n-types 4 \
  --layers L1,L2,L3,L4 \
  --missing-rate 0.08 \
  --outlier-rate 0.03 \
  --ambiguity-rate 0.08 \
  --output-dir data/seed314159
```

生成器包含：

- 已知类型轮廓和类型-地层亲和结构；
- 少量人工分类错误、层位不确定和边界模糊器物；
- 同层/同类型中位数插补所需的缺失单元；
- 量程内偏离和超物理量程两类异常读数；
- 与真实类型和记录层位相关的共现计数。

相同配置与种子重复生成时，四个输入文件字节完全一致。

## 结果目录

```text
results/
  latest_run.json
  runs/<run_id>/
    run_manifest.json
    reports/summary.json
    reports/report.md
    input/                         # 质量、对齐形态、共现、联合矩阵与列权重
    nmf/rank_curve.csv
    nmf/stability_events.csv
    nmf/rank_XXX/
      iterations.csv
      basis_matrix.csv
      coefficient_matrix.csv
      initial_*.csv               # 供独立乘法更新复算
      rank_metadata.json
    selected/
      basis_matrix.csv
      coefficient_matrix.csv
      iterations.csv
    basis_matrix.csv               # 便捷顶层副本
    coefficient_matrix.csv
    rank_curve.csv
    cluster_assignments.csv
    review_list.csv
    component_feature_rankings.json
    component_feature_loadings.csv
    clustering/candidate_k_curve.csv
    clustering/group_means.csv
    clustering/feature_discrimination.csv
    comparison/confusion_*.csv
    comparison/consistency_metrics.json
    comparison/review_summary.json
    comparison_to_previous.json    # 有基线时生成
```

`rank_curve.csv` 保存每个秩的最终误差；各秩 `iterations.csv` 保存逐轮
误差。`initial_*` 与 `iterations.csv` 可用于独立实现乘法更新并复算误差。
`run_manifest.json` 保存秩序列、配置、输入 SHA-256 和选定参数；
`reports/summary.json` 汇总选定秩/簇数、质量计数、指标与复核结果。

固定输入、固定参数时，簇编号、特征排序和报告字段稳定一致。运行 ID
显式指定时便于回看；不指定时由输入指纹和配置哈希生成。

## 测试与验收

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖种子输入字节复现、插补/异常阈值、负值非负化、独立乘法更新误差
对齐、秩超维业务错误、非有限因子回退，以及完整流水线的已知分组 ARI
和重复运行输出一致性。
