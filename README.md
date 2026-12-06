# 艺术品别名分组相似度内核

本项目从零实现一个本地、可复现的分组稀疏矩阵乘内核。它按组解析稀疏特征矩阵与参考权重矩阵，依据填充率和组间尺寸比选择**组内分块**、**组间合并**或**整组填充**，输出别名得分与稳定排序，并以逐组独立稠密矩阵乘做逐元素核验。方案、账目、策略对比和超差清单写入本地 SQLite，无需数据库服务。

## 快速开始

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -U pip
python -m pip install -e .

alias-kernel run --out artifacts/demo
alias-kernel query --ledger artifacts/demo/ledger.sqlite3 \
  --group g05_extreme_sparse
alias-kernel query --ledger artifacts/demo/ledger.sqlite3 \
  --strategy inter_group_merge
alias-kernel runs --ledger artifacts/demo/ledger.sqlite3
```

不安装包也可直接运行：

```bash
PYTHONPATH=src python -m alias_kernel run --out artifacts/demo
PYTHONPATH=src python -m pytest -q
```

默认数据由固定种子 `20261207` 生成，包含：

- `g00_medium_dense`：中等稠密组，走整组填充。
- `g01_sparse_block`：稀疏大组，走组内分块。
- `g02_tiny_merge_a`、`g03_tiny_merge_b`：尺寸悬殊的小组，走组间合并。
- `g04_empty_boundary`：空组边界。
- `g05_extreme_sparse`：全组仅 3 个非零元素的极稀疏边界。
- `g06_wide_sparse`：宽特征稀疏组，走组内分块。
- `g07_large_dense`：最大尺寸组，走整组填充。

## 输出

`alias-kernel run` 默认在输出目录生成：

| 文件 | 内容 |
| --- | --- |
| `input_manifest.json` / `dataset.npz` | 固定种子输入、声明、分布元数据与输入指纹 |
| `run_report.json` | 得分矩阵、别名排序、方案、账目、策略对比、推荐与核验 |
| `adaptive_scores.npz` | 自适应方案的各组稠密得分数组，键映射见报告 `score_arrays` |
| `group_plan.csv` | 分组分块与填充方案表及逐组选择依据 |
| `group_accounting.csv` | 逐组填充元素、有效计算量、填充计算量和访存开销 |
| `strategy_comparison.csv` | 三种固定策略与自适应方案的总耗时、填充率、一致性 |
| `verification_issues.csv` | 逐组稠密真值核验结果与首个不一致位置 |
| `ledger.sqlite3` | 方案、账目、对比、核验的本地持久化账目 |

报告中的 `score_matrices` 和 `alias_rankings` 是完整结果；大规模输入可只读取 `adaptive_scores.npz`。稳定排序规则为：得分降序，得分相同时按 `alias_index` 升序。

## 输入与校验

可直接使用内置生成器，也可通过 `--config config.json` 覆盖数据配置：

```json
{
  "seed": 20261207,
  "value_scale": 0.4,
  "groups": [
    {
      "group_id": "demo",
      "samples": 48,
      "features": 128,
      "alias_names": ["demo-alias-0", "demo-alias-1"],
      "nnz": 12,
      "sparsity": 0.998046875,
      "distribution": "blockwise",
      "distribution_params": {"row_fraction": 0.5, "column_fraction": 0.5}
    }
  ]
}
```

支持的已知非零分布：`uniform`、`row_clustered`、`column_hotspot`、`blockwise`、`empty`。同一配置重复生成时，数组、逐组非零元素和 SHA-256 输入指纹完全一致。

每个组独立校验，错误带稳定 `code` 和 `field_path`，例如：

- `groups[2].group_id`：组编号重复。
- `weights[g01].shape[0]`：特征列数与权重行数不一致。
- `groups[1].nnz`：声明非零数与观测值不一致。
- `groups[1].sparsity`：声明稀疏度与 `1 - nnz/(samples*features)` 不一致。
- `features[g04].shape[0]`：样本数声明不一致。

异常组只进入 `invalid_groups` 和 `load_errors`，其余组继续规划、计算、核验与持久化。

## 调度与账目口径

设行块尺寸为 `BR`，列/特征块尺寸为 `BC`：

```text
row_capacity     = ceil(samples / BR) * BR
feature_capacity = ceil(features / BC) * BC
allocated        = row_capacity * feature_capacity
padding_elements = allocated - nnz
padding_rate     = padding_elements / allocated
alignment_padding = allocated - samples * features
implicit_zeros    = samples * features - nnz
useful_ops        = nnz * aliases
padded_ops        = 实际物化块容量 * aliases
```

因此 `padding_rate` 同时包含分块尾部对齐和稀疏矩阵中的隐式零值，与任务要求的“非零元素数与尺寸”一致。若均分块但组尺寸差异大，尾部对齐和共同容量会显著抬高该指标。空组的分配、填充与计算量均为 0。

自适应决策顺序：

1. 空组：整组填充，零分配。
2. `samples >= BR` 且 `padding_rate >= block_padding_threshold`：组内分块，按行块和活跃特征块累加。
3. `samples <= merge_max_rows`，且行尺寸比、矩阵足迹比均不超过 `merge_size_ratio_threshold`：与相邻小组按共同行、特征和别名容量做块对角组间合并；不足两个候选时回退。
4. 其余组：整组对齐后单次稠密乘。

组间合并使用共同行容量、特征容量和别名容量，把多个组堆叠为块对角权重矩阵，结果仍按各组原尺寸截取。它能减少小组调度次数，但共同容量会产生额外结构填充，账目中单独标注。

每个方案记录实际块形状、行/列块数量、容量、填充元素、对齐填充、隐式零值、有效计算量、填充计算量、估算访存字节、尺寸比、合并块号和原始选择依据。`highest_padding_group` 标注填充率最高组及其成因。

## 策略对比与推荐

`strategy_comparison` 会强制运行三种固定策略，并与自适应方案同场对比：

- 总耗时取多次执行的 `perf_counter` 中位数；范围仅包括内核执行与稳定排序，不含输入生成和 SQLite I/O。
- 每组结果都对比逐组独立稠密参考矩阵乘，记录是否在容差内、最大绝对/相对误差及排序是否与自适应方案一致。
- 推荐使用归一化目标 `0.65 * 相对耗时 + 0.35 * 相对填充率`，避免只看局部最快或只看最低填充；报告给出最快策略、最低填充策略和最终取舍依据。

计时数值天然受机器负载影响；得分、排序、方案、填充账目和一致性判定是确定性的。

## 稠密核验

核验不使用执行器内部结果生成真值，而是对每组重新执行：

```python
reference = sparse_features.to_dense() @ dense_weights
```

判定条件为：

```text
abs(observed - reference) <= atol + rtol * abs(reference)
```

默认 `rtol=1e-9`、`atol=1e-10`。报告中列出超差组、最大相对误差，以及按组顺序和行列顺序找到的首个不一致元素（组号、`row`、`col`、观测值、参考值、误差和容差）。

## SQLite 账目与版本保护

账目使用 Python 标准库 `sqlite3`，包含：

- `runs`：不可变运行记录、方案版本、输入与配置/方案哈希。
- `group_plans`：逐组策略、实际块尺寸、填充账目和原始 `rationale`。
- `strategy_comparisons` / `strategy_groups`：策略总耗时、填充率、逐组一致性。
- `verification_groups` / `verification_issues`：逐组核验与超差清单。

写入使用 `BEGIN IMMEDIATE`。同一个 `scheme_version`：

- 输入、调度配置、方案和账目完全相同：幂等返回原 `run_id`，不覆盖旧行。
- 任一内容发生变化：抛出 `SchemeVersionConflict`，要求先修改 `--scheme-version`。

不同版本会追加新运行，旧版本仍可按 `--scheme-version` 回查。示例：

```bash
alias-kernel run --out artifacts/v2 --scheme-version adaptive-v2
alias-kernel query --ledger artifacts/v2/ledger.sqlite3 \
  --group g02_tiny_merge_a --scheme-version adaptive-v2
```

## 测试

```bash
PYTHONPATH=src python -m pytest -q
```

测试覆盖：

- 固定种子重跑数组与指纹一致，保存/装载往返一致。
- 空组、单组极稀疏、组间尺寸悬殊三类边界。
- 重复组编号、特征/权重内维不一致、声明非零/稀疏度不匹配。
- 坏组隔离，其余组继续执行。
- 三策略触发、逐元素稠密核验、稳定并列排序。
- 同版本幂等、同版本变更冲突、新版本追加与按组/策略回查。
