# 种质保存申请离线审读工具

这是一个不依赖网络与账号的本机命令行工具。它把历史申请训练成一对多逻辑回归多标签分类器，用分层验证集搜索逐标签阈值，再对待审申请完成中文分词、规范词归一、多标签判定、层级修正、人工复核与 SQLite 留档。

## 快速开始

环境要求：Python 3.10+、NumPy、SciPy、scikit-learn、jieba。

```bash
python3 -m pip install -r requirements.txt
python3 main.py run
```

`python3 main.py run` 等价于：

```bash
python3 main.py run \
  --historical data/historical_applications.json \
  --pending data/pending_applications.json \
  --catalog data/seed_catalog.json \
  --hierarchy data/hierarchy_constraints.json \
  --db germplasm_review.sqlite3 \
  --report artifacts/run_report.json \
  --validation-predictions artifacts/validation_predictions.json
```

也可以使用 `python3 -m germplasm_review`，或安装后使用 `germplasm-review`。省略子命令时默认执行 `run`。

主要产物：

- `germplasm_review.sqlite3`：待审申请的最新判定与修订记录。
- `artifacts/run_report.json`：规范化词序列、逐标签概率、修正记录、阈值对比、复核清单。
- `artifacts/validation_predictions.json`：供独立指标脚本复算的验证集预测。
- stdout：与报告同结构的 JSON；`business_code=E_HIER` 或结构错误时进程返回码为 `2`。

## 常用命令

```bash
# 查询同一申请的最新判定、特征维度、阈值版本与修订记录
python3 main.py query --db germplasm_review.sqlite3 P-001

# 校验层级表；失效示例会返回 E_HIER、首个违规条目和退出码 2
python3 main.py validate-hierarchy --hierarchy data/hierarchy_invalid.json

# 独立复算验证集指标，并与 run_report 中的 F1 比对
python3 scripts/evaluate_metrics.py \
  --predictions artifacts/validation_predictions.json \
  --report artifacts/run_report.json \
  --output artifacts/independent_metrics.json

# 自动测试
python3 -m unittest discover -s tests -v
```

## 处理流程

1. **规范化**：jieba 词性标注，加最长词表匹配；种子名、父类、质量性状及别名被替换为规范词，数字、百分比和计量单位保留原写法。每个词项带有原文半开区间 `[start, end)`，可通过 `text[start:end]` 原样回取。
2. **特征与模型**：规范化词的 unigram/bigram、词类型、词性、2–4 字符 n-gram；训练集内建固定特征词表，未见特征显式汇总到 `<UNK>` 维度并报告次数，不使用测试期重分词后的新词表。
3. **多标签分类**：`OneVsRestClassifier(LogisticRegression(liblinear, class_weight="balanced"))`，输出每标签连续概率和阈值化标签。
4. **层级修正**：识别父类缺失、子类缺失和互斥共存。子类存在而父类缺失时补入概率最高的父类；互斥项保留概率较高者；父类存在但具体子类不唯一时不擅自补猜，进入人工复核。每条违规包含 `rule_id`、标签、概率与动作。
5. **阈值搜索**：按标签频率划分为低频/高频候选序列，在分层验证集上逐标签最大化 F1。并列时依次比较精确率、召回率、与 0.50 的距离，最后取较大阈值，保证结果确定。
6. **人工复核**：概率低于 `--confidence` 的标签生成候选项；证据只记录原文实际切片，并标记 `verified_slice=true`。
7. **SQLite**：同一 `application_id` 再提交时整体替换最新快照，并写一条包含旧快照、新快照、特征维度与阈值版本的修订记录。
8. **独立验收**：`scripts/evaluate_metrics.py` 不导入本包指标模块，自行复算 micro/macro/samples 精确率、召回率与 F1。

指标约定：对应分母为零时取 `0.0`，不产生除零异常。

## 数据契约

所有文件均为 UTF-8 JSON。

### 申请文件

```json
[
  {
    "application_id": "P-001",
    "text": "现收到黄豆发芽率偏低、含水偏高，另附苞谷与红粮各一份。",
    "labels": ["豆科", "大豆", "发芽率偏低", "含水率偏高", "禾本科", "玉米", "高粱"]
  }
]
```

历史申请使用 `labels` 作为监督标注；待审申请可不带 `labels`。

### 种质质量特征对照表

```json
{
  "version": "seed-catalog-v1",
  "labels": [
    {"name": "豆科", "type": "parent", "aliases": ["豆类"]},
    {"name": "大豆", "type": "seed", "parent": "豆科", "aliases": ["黄豆", "毛豆"]},
    {"name": "发芽率", "type": "trait", "predictable": false, "aliases": ["出苗率"]},
    {"name": "发芽率偏低", "type": "quality", "aliases": ["发芽率低", "出苗率偏低"]}
  ],
  "parent_relations": [
    {"rule_id": "H101", "parent": "豆科", "child": "大豆"}
  ],
  "mutual_exclusions": [
    {"rule_id": "X101", "from": "发芽率偏低", "to": "发芽正常"}
  ]
}
```

`type=trait` 且 `predictable=false` 的词只参与归一化和证据匹配，不作为分类标签。目录也接受 `seeds`、`categories`、`quality_traits`、`parent_child`、`exclusions` 等常用别名键。

### 层级约束表

```json
{
  "version": "hierarchy-v1",
  "labels": ["豆科", "大豆", "发芽率偏低", "发芽正常"],
  "parent_rules": [
    {"rule_id": "H101", "parent": "豆科", "child": "大豆"}
  ],
  "exclusion_rules": [
    {"rule_id": "X101", "from": "发芽率偏低", "to": "发芽正常"},
    {"rule_id": "X102", "from": "发芽正常", "to": "发芽率偏低"}
  ]
}
```

结构校验覆盖未知父级/子类、未知互斥标签、层级成环和仅在单侧声明的互斥边。任一项失败即返回：

```json
{
  "ok": false,
  "business_code": "E_HIER",
  "first_violation": {
    "type": "unknown_parent",
    "rule_id": "H990",
    "labels": ["大豆", "不存在的豆科亚门"]
  }
}
```

此时仍可输出模型概率，但不会执行任何层级修正。

## SQLite

- `applications`：当前快照，含 `normalized_tokens_json`、`labels_json`、`probabilities_json`、`corrections_json`、`violations_json`、`review_items_json`、`feature_dimension`、`threshold_version`、`hierarchy_version`、`model_version`。
- `application_revisions`：每次覆盖前的一条修订记录，含旧快照、新快照和判定依据版本。
- `run_metadata`：最近一次训练与阈值元数据。

`query` 会返回当前快照与 `revisions` 数组。

## 样例与测试

- `data/historical_applications.json`：120 份可复现历史申请。
- `data/pending_applications.json`：12 份待审申请，含地方别名、数字百分比和歧义文本。
- `data/hierarchy_invalid.json`：未知父级、成环和互斥反向声明缺失的失效示例。
- `tools/generate_sample_data.py`：重新生成上述样例。

测试覆盖偏移逐字对齐、别名归一、未知特征、层级修正、`E_HIER`、阈值确定性、零分母、SQLite 修订、独立指标复算及复核证据回取。
