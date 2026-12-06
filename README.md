# 构象骨架-性质覆盖工作台

本工作台在本机离线运行，用课题组约定的骨架名单、PSA/MW 区间、参考分布和逐层最低覆盖阈值，检查一批文本条件生成构象是否覆盖了目标化学空间。流程包括：

1. 逐条归并骨架同义词并落入唯一 `骨架 × PSA 区间 × MW 区间` 单元；非法条目显式单列。
2. 对每个参考层计算平滑覆盖评分、稀疏标记、期望/实际计数和偏离方向。
3. 从稀疏层与不可分层记录生成逐单元缺口清单。
4. 依据条件文本骨架词/性质词和来源模型集中度，将缺口归因为条件未驱动、采样偏置或待定。
5. 生成可执行的补充条件文本和重采样配比建议。
6. 综合覆盖指标、未覆盖骨架/区间、关键缺口归因给出虚拟筛选可用性结论。
7. 将全部结果写入本地 SQLite，支持按 `batch_id` 回查和批次前后对比。

## 环境与快速运行

```bash
python3 --version
python3 -m pip install -r requirements.txt

# 生成固定种子的定义、4 个场景样本和逐条真值
python3 -m coverage_workbench generate --out-dir data --seed 20261207 --scenario all

# 评估混合缺口场景，写入 SQLite 并输出终端摘要
python3 -m coverage_workbench evaluate \
  --definitions data/definitions.json \
  --samples data/samples_mixed.jsonl \
  --db results/coverage_results.sqlite3 \
  --json-out results/report_mixed.json

# 回查历史批次、列批次、比较两个批次
python3 -m coverage_workbench report \
  --db results/coverage_results.sqlite3 \
  --batch-id synth-mixed-s20261207
python3 -m coverage_workbench list --db results/coverage_results.sqlite3
python3 -m coverage_workbench compare \
  --db results/coverage_results.sqlite3 \
  --base-batch synth-rare_missing-s20261207 \
  --target-batch synth-mixed-s20261207
```

`python -m coverage_workbench evaluate` 可省略命令名，直接运行 `python -m coverage_workbench --definitions ... --samples ...`；若完全不带参数，则按默认路径执行评估。默认路径为 `data/definitions.json`、`data/samples_mixed.jsonl` 和 `results/coverage_results.sqlite3`。

## 定义文件

定义文件是 JSON，核心结构如下：

```json
{
  "schema_version": "1",
  "backbones": [
    {
      "canonical": "n_heterocycle",
      "label": "含氮杂环",
      "synonyms": ["含氮杂环", "吡啶", "pyridine"],
      "text_keywords": ["含氮杂环", "吡啶", "pyridine"],
      "critical": true
    }
  ],
  "psa_intervals": [
    {
      "id": "psa_high",
      "label": "80-200",
      "min": 80,
      "max": 200,
      "include_min": true,
      "include_max": true,
      "text_keywords": ["高极性", "高PSA"],
      "critical": true
    }
  ],
  "mw_intervals": [
    {
      "id": "mw_mid",
      "label": "200-400",
      "min": 200,
      "max": 400,
      "include_min": true,
      "include_max": false,
      "text_keywords": ["中等分子量"]
    }
  ],
  "reference_distribution": [
    {
      "backbone": "n_heterocycle",
      "psa_interval": "psa_high",
      "mw_interval": "mw_mid",
      "expected_share": 0.05,
      "threshold": 0.75
    }
  ],
  "coverage": {
    "min_coverage_score": 0.75,
    "smoothing_alpha": 0.5,
    "model_concentration_threshold": 0.60
  },
  "attribution": {
    "model_concentration_threshold": 0.60
  }
}
```

规则：

- 骨架名先做 NFKC、空白归一和大小写归一，再按 `canonical/label/synonyms` 查表。未知骨架不会被吸附到任何已定义骨架。
- PSA 和 MW 区间使用显式 `include_min/include_max` 边界；区间必须互不重叠。数值不落入任何区间时记为 `psa_out_of_range` 或 `mw_out_of_range`。
- 参考分布可写 `expected_share`，也可全量写 `expected_count`，两种模式不能混用。份额会归一后乘以 `可分层样本数` 得到本批次期望计数。不可分层样本不进入该分母。
- `reference_distribution` 中未列出但实际出现的单元也会展示，期望计数为 0，不标记稀疏。
- 每个参考单元可单独设置 `threshold`，否则使用 `coverage.min_coverage_score`。
- `critical=true` 会传递到对应骨架、区间或交叉单元，用于总体结论的关键缺口判定。

也可用 `--reference reference.json` 单独提供参考分布。

## 构象清单

支持 JSONL（每行一条）或 JSON 数组，也支持 `{"samples": [...]}`。字段兼容别名：

- 样本 ID：`sample_id` / `conformer_id` / `id`
- 批次：`batch_id` / `generation_batch_id` / `batch`
- 条件文本：`condition_text` / `prompt` / `condition`
- 骨架：`scaffold` / `backbone_name` / `scaffold_name` / `backbone`
- PSA：`psa` / `psa_value` / `polar_surface_area`
- MW：`mw` / `molecular_weight` / `mol_weight`
- 来源模型：`source_model` / `model_id` / `generator_model`

示例：

```json
{"sample_id":"S001","batch_id":"batch-1","condition_text":"目标骨架：吡啶；高极性；中等分子量","scaffold":"吡啶","psa":92.1,"mw":310.2,"source_model":"model_A"}
```

同一文件出现多个批次时需用 `--batch-id` 指定，或拆分文件。重复 `sample_id` 会直接报错，避免破坏分母。

## 覆盖评分

设某参考单元的归一期望份额为 `s`、本批可分层样本数为 `N`、平滑系数为 `α`：

```text
expected_count = s * N
prior          = α * s
coverage_score = min(1, (actual + prior) / (expected_count + prior))
is_sparse      = expected_count > 0 and coverage_score < threshold
deficit        = max(0, expected_count - actual)
surplus        = max(0, actual - expected_count)
```

先验按 `s` 缩放，而不是给所有层加相同伪计数。这样小层不会因为期望本来低就被平滑成“已覆盖”，同时评分是相对比例，不受大层绝对样本数淹没。每层仍保留原始 `actual_count`、`expected_count`、`coverage_score`、`threshold`、`deficit/surplus` 和 `under/over/aligned` 方向。

另有汇总指标：

- `aggregate_coverage = Σ min(actual, expected) / Σ expected`
- `expected_weighted_coverage_score = Σ(share × coverage_score)`
- `sparse_rate = 稀疏参考层数 / 参考层数`
- `unlayerable_rate = 不可分层样本数 / 全部样本数`

## 缺口与归因

覆盖缺口以交叉单元为单位生成，例如 `桥环骨架 × PSA 80-200 × MW 200-400` 与 `桥环骨架 × PSA 40-80 × MW 200-400` 是两条独立缺口，不合并。字段包含骨架、PSA/MW 边界、实际/期望计数、覆盖评分、样本亏空量。不可分层样本逐条进入独立 `unlayerable_record` 缺口，并说明原因码。

归因证据范围是全部输入样本的条件文本与来源模型：

1. 条件文本为空：`pending`，缺失证据 `condition_text`。
2. 同一条件文本未同时出现目标骨架词、目标 PSA 区间词、目标 MW 区间词：`condition_not_driven`，并列出 `backbone_text`、`psa_text`、`mw_text` 或 `combined_condition` 中缺少的要素。
3. 三类词同时出现，但所有样本都没有来源模型标识：`pending`，缺失证据 `sample_source_model`。
4. 三类词同时出现且来源模型 dominant share 达到 `model_concentration_threshold`：`sampling_bias`。
5. 三类词同时出现但模型集中度低于阈值：`pending`，缺失证据 `model_sampling_concentration`。

不可分层记录因没有参考期望或合法区间，统一进入 `pending`，并列出所需的骨架映射/PSA 区间/MW 区间/参考层定义证据。

重采样建议逐缺口生成：

- `condition_not_driven` → `supplement_condition_text`，给出目标骨架、目标 PSA/MW 区间及可直接使用的中文条件文本。
- `sampling_bias` → `rebalance_sampling`，给出目标交叉单元、至少增加条数、参考份额、PSA/MW/骨架配比。
- `pending` → `collect_evidence`，不强行二选一，只列出待补证据。
- `unlayerable_record` → `repair_metadata`，列出来自原定义的合法骨架名和区间边界，但不会自动改派。

建议中的骨架 canonical/label、区间 ID、上下界和文本词均直接取自定义对象。

## 总体结论

结论分 `usable`、`usable_with_caution`、`not_usable`。判定同时使用：

- `aggregate_coverage`
- `sparse_rate`
- 未覆盖骨架数
- 未充分覆盖的 PSA/MW 区间数
- 不可分层率
- 关键稀疏层数量
- 关键缺口归因（条件未驱动/采样偏置/待定）

结论文本会回引稀疏层数、未覆盖骨架数、未充分覆盖区间数、关键缺口归因计数、总体覆盖率和不可分层数。每条触发项写入 `conclusion_triggers`，不会只凭单一层数下结论。

## SQLite 结果库

默认路径 `results/coverage_results.sqlite3`。主要表：

- `runs`：批次级指标、结论、输入哈希、完整定义和配置。
- `sample_assignments`：逐条构象的归层结果与原始元数据。
- `unlayerable_records`：不可分层条目及原因。
- `layer_evaluations`：逐 `骨架 × PSA × MW` 层评分与稀疏标记。
- `dimension_coverage`：骨架、PSA、MW 三个维度上的汇总覆盖。
- `coverage_gaps`：逐单元缺口及归因证据。
- `resampling_recommendations`：逐缺口重采样建议。
- `conclusion_triggers`：总体结论触发条目。

同一 `batch_id` 重复写入时，在一个事务内删除该批次全部旧记录后重新插入，不会追加重复行。`report/list/compare` 均按批次读取。

## 合成数据与真值

`generate` 默认写 4 个场景：

- `common_concentration`：苯环/直链明显集中。
- `rare_missing`：桥环完全缺失，且条件文本也未提桥环。
- `property_shift`：PSA 整体向低/中极性偏移，部分高极性条件已提及但输出未落到。
- `mixed`：同时包含常见骨架集中、桥环缺失、高极性区间稀疏，并含 1 条未知骨架和 1 条 PSA 越界样本。

每个样本行带 `truth_backbone`、`truth_psa_interval`、`truth_mw_interval`、`truth_layerable` 和条件目标真值。每个场景另写 `truth_<scenario>.json`，包含样本顺序、每层真值计数、参考分布和场景决策参数。评估器不使用这些真值字段。

同一种子下，样本顺序、数值、条件文本、分层真值、定义文件和套件清单均字节可复现。`mixed`、种子 `20261207` 的验收摘要为：

```text
总样本 182 = 可分层 180 + 不可分层 2
参考层 36，稀疏层 23
未覆盖关键骨架 1 个：桥环骨架
PSA 80-200：actual 6 / expected 68.4
缺口归因：condition_not_driven=12, sampling_bias=11, pending=2
结论：not_usable
```

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖区间边界与同义词、逐条真值一致性、评分公式与稀疏标记、逐骨架逐区间缺口、三类归因和待定分支、建议引用合法性、SQLite 整批替换、历史批次查询、固定种子字节复现及 CLI 端到端流程。
