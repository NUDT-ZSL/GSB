# 术语知识图谱补全审核

本项目是一个完全离线的 Python 3.10+ 工具：读取多来源三元组、本体约束和候选补全，完成证据归一、类型约束负采样、浅层图嵌入训练、稳定候选排序、本体约束拦截、人工复核清单和增量一致性比对。

## 快速开始

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 run.py
python3 -m unittest discover -s tests -v
```

默认入口为 `run.py`，默认配置为 `data/config.json`。所有输入、训练和评分均在本机完成，不访问网络。

常用覆盖参数：

```bash
python3 run.py \
  --ontology data/ontology.json \
  --triples data/triples.jsonl \
  --candidates data/candidates.jsonl \
  --incremental-triples data/incremental_triples.jsonl \
  --seed 20261201 --dim 16 --epochs 240 --top-k 10 \
  --output-dir artifacts
```

`--triples`、`--candidates` 和 `--incremental-triples` 可以重复传入。

## 输入格式

支持 `.json` 数组/对象和 `.jsonl` 逐行记录。JSON 对象可使用 `triples`、`candidates`、`records`、`items` 或 `data` 作为记录数组字段。

### 三元组证据

```json
{"head":"machine_learning","relation":"is_a","tail":"artificial_intelligence","source_doc":"doc-a-v1","confidence":0.92}
```

也支持一条记录带多个来源：

```json
{
  "head": "bert",
  "relation": "developed_by",
  "tail": "lab_a",
  "sources": [
    {"doc_id": "doc-1", "confidence": 0.91},
    {"doc_id": "doc-2", "confidence": 0.86}
  ]
}
```

- 实体类型默认来自本体 `entities` 表；也可在记录中写 `head_type`、`tail_type`。
- 关系别名会在载入时归一，例如 `subclass_of` 可映射到 `is_a`。
- 同一规范三元组按来源文档合并，同一文档重复时保留最高置信度。
- 无来源证据的三元组作为 `E1005` 拒绝，不进入训练正例。

### 候选补全

```json
{"head":"cnn","relation":"evaluated_by","tail":"f1","source_doc":"cand-doc-08","confidence":0.88}
```

候选可以不带来源字段；这类候选仍会打分并显示排序，但会进入 `evidence_pending` 分区，而不是正式复核清单。候选与既有图谱真值重合时，会补充其图谱来源，便于回溯。

### 本体

```json
{
  "entity_types": ["field", "method", "metric", "organization"],
  "entities": {
    "bert": {"types": ["method"], "label": "BERT"}
  },
  "relations": {
    "is_a": {
      "domain": ["method", "field"],
      "range": ["field", "method"],
      "cardinality": {"max_per_head": 1, "max_per_tail": 10},
      "mutex": ["part_of"],
      "aliases": ["subclass_of"]
    },
    "narrower_than": {
      "domain": ["field"],
      "range": ["field"],
      "parent_relation": "broader_than"
    }
  },
  "relation_hierarchy": {
    "narrower_than": {"parent": "broader_than"}
  }
}
```

- `cardinality` 支持 `max_per_head`、`max_per_tail`、`max_per_pair`。
- `mutex` 为对称互斥关系；候选与同一头尾实体上的已存互斥边同时出现时整条拦截。
- `parent_relation` 或 `relation_hierarchy` 表示层级约束；补全下位关系要求同一头尾实体已有上位关系。
- 关系缺少 `domain` 或 `range` 不终止整批处理，引用该关系的记录会分别得到 `E1002` 或 `E1009`。

## 打分与排序

模型为 TransE 风格的浅层关系感知嵌入：

```text
embedding_score(h, r, t) = -||e_h + r_r - e_t||^2
loss = max(0, margin + score(negative) - score(positive))
```

每个关系有独立低维向量，实体共享低维向量。负例只从关系定义域/值域允许类型的实体池中替换头或尾，并且剔除既有图谱真值。负例采样使用固定 seed、正例排序和逐边 SHA-256 派生随机流，因此同一输入得到完全相同的负例集合。训练轮数、维度、学习率、margin 和负例数均由配置给出。

候选最终分数：

```text
positive_term = embedding_weight * embedding_score
              + confidence_weight * confidence
              + source_coverage_weight * log(1 + source_count)

negative_penalty = sum(negative_weight * margin_violation)

final_score = positive_term - negative_penalty
```

`review_list.json` 中每条记录都有 `score_decomposition`，逐项列出正例项、每个候选负例的 `negative_embedding_score`、`margin_violation` 与 `contribution`。

排序规则固定为：

```text
final_score 降序 -> head -> relation -> tail 字典序升序
```

先对全部有效唯一候选排序，再应用 `max_candidates`，最后截取 Top-K，因此结果不依赖输入文件顺序。

## 约束与复核清单

每次评估候选时生成稳定约束标识，例如：

- `CARD:is_a:max_per_head`：基数已满。
- `MUTEX:is_a:part_of`：同一头尾实体出现互斥关系。
- `HIER:narrower_than:broader_than`：下位关系缺少已存在的上位关系。
- `DIRECTION-REVERSE:related_to`：候选方向与已有反向边冲突。
- `CONFLICT-GROUP:CG-DIR-0001`：候选本身属于已识别的方向冲突组。

每条记录包含候选三元组、`final_rank`、约束结论、`violation_constraint_ids`、可读的 `blocking_reasons`、来源文档和分数摘要。无来源候选单独写入 `evidence_pending.json`。

## 增量更新

增量批次先与基础图谱合并，受影响实体取新增三元组的头尾端点。增量路径只重算包含这些实体的候选；全量路径重算合并后图谱上的全部候选，再投影到同一邻域做逐条比较。

比较维度包括：

- 邻域排序位次；
- 最终分数；
- 约束通过结论与违反标识；
- 回溯来源文档集合；
- 任一侧缺失的候选。

差异分类为 `order_mismatch`、`score_mismatch`、`constraint_conclusion_mismatch`、`evidence_mismatch`、`missing_in_incremental` 和 `missing_in_full_rebuild`，写入 `incremental_report.json`。报告同时保留增量邻域结果、全量重建完整排名和全量结果在受影响邻域上的投影。

## 错误码

单条错误只跳过该记录，不会终止批次；错误汇总写入 `run_report.json` 和 `error_summary.json`，重复错误按记录内容去重并保留原始出现次数。

| 错误码 | 含义 |
| --- | --- |
| `E1001` | 实体类型未在本体声明 |
| `E1002` | 关系定义域缺失 |
| `E1003` | 置信度越界或不是有限数值 |
| `E1004` | 候选引用不存在实体 |
| `E1005` | 来源证据缺失 |
| `E1006` | 必填字段缺失 |
| `E1007` | 关系未在本体声明 |
| `E1008` | 实体类型不满足关系定义域或值域 |
| `E1009` | 关系值域缺失 |
| `E1010` | 实体类型未知 |
| `E1011` | 输入文件不可读或格式不支持 |
| `E1012` | JSON 记录结构不合法 |
| `E1013` | 本体或配置定义不合法 |

## 输出产物

默认写入 `artifacts/`：

- `run_report.json`：完整运行报告，包含图谱、训练、候选、错误和增量结果。
- `review_list.json`：正式人工复核清单与待补证据分区。
- `top_candidates.json`：稳定 Top-K。
- `evidence_pending.json`：缺少来源证据的候选。
- `incremental_report.json`：增量邻域结果、全量重建投影和逐条差异。
- `embedding_snapshot.npz`：基础图谱实体/关系向量和训练超参。
- `embedding_snapshot_incremental.npz`：增量合并图谱快照。
- `negative_samples.jsonl`：实际训练负例，便于复现审核。
- `error_summary.json` 和 `graph_summary.json`：错误与图谱摘要。

嵌入快照可由 `EmbeddingModel.load(path)` 回读，回读后的 `score()` 与训练时一致。

## 样例与验收

样例图谱含 12 个实体、11 条有效边、2 个冲突组，覆盖：

- 同义关系别名和来源合并；
- 方向相反冲突和关系互斥冲突；
- 基数、互斥、层级和反向方向拦截；
- 缺少来源证据的待补分区；
- 新增三元组后的邻域增量重算与全量一致性；
- `E1001`、`E1002`、`E1003`、`E1004` 等错误隔离。

运行 `python3 -m unittest discover -s tests -v` 会验证证据归一、负例可复现、快照回读复现、同分排序稳定、约束标识和增量一致性。
