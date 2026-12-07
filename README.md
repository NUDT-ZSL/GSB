# 跨语种文献检索排序工作台

这是一个本机离线运行的相关性重排工作台。输入固定种子生成的跨语种检索会话、随机曝光子集和带真值相关性标注的文献元数据，系统会：

1. 按原语种、目标语种和规范化查询归并查询族；
2. 只用随机曝光子集估计位置倾向，并输出 Wilson 置信区间与稳定性标记；
3. 按逆倾向权重学习文档相关性得分；
4. 对每个查询族重排并列出原名次、新名次、变动方向和主要驱动曝光；
5. 在位置分层上并排比较原始点击排序、IPS 重排与真值排序；
6. 把改善分解为相关性信号与位置偏好消除两部分；
7. 输出高相关零点击、高点击低加权得分等低置信复核项；
8. 将所有核心记录写入 SQLite，并支持按查询族回看及逐字段重载。

整个流程只依赖 Python 标准库和 NumPy，不访问网络或外部服务。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 -m rank_workbench demo --root artifacts --seed 20261208
```

`demo` 会在 `artifacts/` 下生成：

- `sample_data/`：固定种子的会话、文献、随机曝光、换位探针与真值；
- `workbench.sqlite3`：位置倾向、得分、贡献样本、重排、评估和复核表；
- `demo_run/`：完整输出与 `verification.json`；
- `demo_run/reloaded/`：从 SQLite 重载出的同构输出，用于逐字段核对。

也可以分步运行：

```bash
python3 -m rank_workbench generate --seed 20261208 --out artifacts/sample_data

python3 -m rank_workbench run \
  --sessions artifacts/sample_data/sessions.jsonl \
  --documents artifacts/sample_data/documents.jsonl \
  --random-exposures artifacts/sample_data/random_exposures.jsonl \
  --db artifacts/workbench.sqlite3 \
  --out artifacts/demo_run \
  --seed 20261208

python3 -m rank_workbench verify \
  --dataset artifacts/sample_data \
  --db artifacts/workbench.sqlite3 \
  --out artifacts/demo_run
```

生成的 `run_id` 会打印在命令结果和 `verification.json` 中。

```bash
# 查看某个查询族的重排、得分、倾向桶和支撑样本
python3 -m rank_workbench inspect \
  --db artifacts/workbench.sqlite3 \
  --run-id <run_id> \
  --family <family_id>

# 从数据库重载全部输出
python3 -m rank_workbench reload \
  --db artifacts/workbench.sqlite3 \
  --run-id <run_id> \
  --out artifacts/reloaded
```

## 输入格式

### 文献元数据

`documents.jsonl` 每行一部文献。相关性标签挂在查询判定上：

```json
{
  "document_id": "doc_01_01",
  "source_lang": "zh",
  "target_lang": "en",
  "kind": "original",
  "is_translation": false,
  "title": "敦煌 遗书 唐代 写本 · 原件 1",
  "original_title": "敦煌 遗书 唐代 写本 · 原件 1",
  "translation_title": "Dunhuang manuscripts Tang dynasty · 译本 1",
  "topics": ["敦煌", "写本", "唐代"],
  "judgments": [
    {
      "query": "敦煌 遗书 唐代 写本",
      "query_normalized": "敦煌 遗书 唐代 写本",
      "relevance": 3
    }
  ]
}
```

也支持 `relevance_judgments` 映射，或文档级 `query` + `relevance` 字段。读取层使用 NFKC、casefold 和空白/标点归一化来对齐查询。

### 会话日志

既支持嵌套会话，也支持逐条曝光记录。嵌套示例：

```json
{
  "session_id": "session_001",
  "query": "敦煌 遗书 唐代 写本",
  "source_lang": "zh",
  "target_lang": "en",
  "is_random_exposure": true,
  "items": [
    {
      "exposure_id": "exp_001",
      "document_id": "doc_01_01",
      "position": 1,
      "clicked": true,
      "skipped": false,
      "true_relevance": 3
    }
  ]
}
```

若 `clicked` 字段缺失或为 `null`，记录不会丢弃：`click_missing` 为 `true`，`clicked` 保留为 `null`，匹配清单中的 `click_status` 为 `missing_click_field`。缺失点击不计入倾向的点击率分母，但仍计入曝光审计数量和缺失比例。

`random_exposures.jsonl` 可以是独立平铺文件，只用于提供随机曝光的 `exposure_id` 集合；也可以重复包含完整曝光字段。传入该文件后，只有集合内曝光参与倾向估计。

## 倾向估计

倾向只用 `is_random_exposure=true` 或随机曝光文件中的记录估计，全量偏置日志不参与。位置按默认桶 `1-2`、`3-5`、`6-10`、`11+` 汇总，边界可通过 `--bucket-edges` 修改。

CTR 单独只能识别相对位置倾向，因为点击概率还包含候选集的平均相关性。因此核心倾向值为：

```text
propensity(bucket) =
    smoothed random-exposure click rate(bucket)
    / smoothed random-exposure click rate(reference bucket)
```

首个有正点击率的桶为参照桶。表中同时保留：

- 绝对随机曝光点击率；
- 绝对点击率的 Wilson 95% 区间；
- 相对倾向的区间；
- 每个桶的曝光数、有效点击样本数、缺失点击数；
- `high` / `medium` / `low` / `unusable` 稳定性与原因。

样本过少、区间过宽或缺失率过高的桶会显式标记，不会被当成稳定权重来源。

## 相关性打分

假设：

```text
clicked ~ relevance * position_propensity
```

对随机曝光子集内已知点击结果的曝光构造 IPS 伪结果：

```text
pseudo_relevance = clicked / propensity
```

每个查询族训练一个带 L2 正则的岭回归模型，特征包括文档身份和跨语种元数据特征（原题/译本标题重叠、主题重叠、是否译本、标题长度等）。输出每个文档的：

- 族内校准后的 `score`；
- 未校准模型值 `score_raw`；
- IPS 点击率估计；
- 支撑曝光 ID、权重、倾向桶、倾向值、是否点击；
- 主驱动加权样本；
- 缺失点击曝光数。

权重和倾向桶逐曝光写入 `score_contributions`，因此可追溯某个得分由哪些随机曝光支撑。模型对文档身份使用强收缩，在内容证据与少量点击证据之间平滑，避免单个低位置点击造成过度放大。

## 重排与评估

原始点击排序按全量日志中的点击数降序排列；IPS 排序按加权相关性得分降序排列。每项重排记录包含：

- `old_rank`、`new_rank`、`rank_delta`、`direction`；
- 新旧得分、真值相关性；
- 主驱动曝光和支撑样本数；
- 涉及的倾向桶。

评估只使用随机曝光子集，并按位置桶分层。每层并排输出：

- `raw_click`：全量点击排序；
- `unweighted_ablation`：相同模型但不做逆倾向修正；
- `reranked`：IPS 重排；
- `oracle`：真值相关性排序。

指标包括 NDCG@5、MRR（相关性 >= 2）和 Precision@3（相关性 >= 2）。NDCG@5 的改善按以下可加消融拆分：

```text
total_gain = reranked - raw_click
relevance_signal = unweighted_ablation - raw_click
position_bias_removal = reranked - unweighted_ablation
total_gain = relevance_signal + position_bias_removal
```

同时输出相对真值的修正前/修正后差距、已闭合差距比例和主导来源。该拆分明确显示改善究竟来自元数据相关性信号，还是来自 IPS 消除位置偏好。

## 低置信复核

`review_queue.json` 会标记：

- 真值相关性高但零点击；
- 真值相关性高但加权得分低；
- 原始点击率高但加权后相关性低；
- 加权得分高但真值相关性低；
- 支撑样本不足、存在缺失点击或主倾向桶不稳定。

每条记录含背离方向、原因、支撑样本数、原始点击率、IPS 点击率、加权得分、真值相关性及主驱动曝光。

## 输出文件

| 文件 | 内容 |
| --- | --- |
| `query_families.json` | 查询族归并结果和匹配文档 ID |
| `matched_documents.jsonl` | 每个曝光-文档匹配记录，含位置、点击、跳过、缺失标记、真值 |
| `propensity.json` | 随机曝光位置桶、相对倾向、置信区间、稳定性 |
| `relevance_scores.jsonl` | 每个查询族-文档的相关性得分和证据摘要 |
| `score_contributions.jsonl` | 每个得分背后的逐曝光权重来源 |
| `rerank.json` | 每个查询族的排序集合与完整重排明细 |
| `rerank_changes.jsonl` | 逐文档位次变动与主驱动样本 |
| `evaluation.json` | 位置分层指标、真值对照和偏差分解 |
| `review_queue.json` | 优先复核清单 |
| `run_summary.json` | 运行摘要、配置和输入计数 |
| `verification.json` | 验收检查结果（由 `verify` 生成） |

## SQLite 结构

数据库包含以下核心表：

- `runs`：运行配置、输入哈希和摘要；
- `query_families`：查询族和匹配文档；
- `matched_documents`：含缺失点击标记的曝光匹配记录；
- `propensity_buckets`：位置倾向、区间和稳定性；
- `relevance_scores`：加权相关性得分；
- `score_contributions`：逐曝光权重、倾向桶和伪结果；
- `rerank_items`：新旧位次、方向和主驱动曝光；
- `evaluation_layers`：位置分层指标；
- `review_queue`：低置信复核项；
- `run_artifacts`：用于逐字段重载的规范 JSON 记录。

`inspect` 命令会按 `family_id` 联查得分、贡献样本、重排项和位置倾向，便于回看某次重排的驱动证据。

## 固定种子真值与验收

生成器使用 `numpy.random.default_rng(seed)`，输出：

- 已知分级相关性；
- 植入的位置 examination factor；
- 每个样本的真实相关性、真实位置因子和真实点击概率；
- 随机曝光子集；
- 特制的同文档首屏/末屏换位探针；
- `ground_truth.json` 中的桶级真值。

`verify` 自动核对：

1. 相对倾向和绝对点击率的置信区间是否覆盖生成器真值；
2. 每个位置层中 IPS 重排相对真值的差距是否小于原始点击排序；
3. 同文档换位后，IPS 加权估计相对真值的 MAE 及首末屏分歧是否小于原始点击率；
4. SQLite 重载输出是否与首次输出逐字段一致，按查询族记录是否一致。

默认演示数据（`seed=20261208`）的稳定结果：

```text
NDCG@5 raw_click=0.7708
NDCG@5 unweighted_ablation=0.8585
NDCG@5 reranked=0.9606
NDCG@5 oracle=1.0000
improvement=0.1898
  relevance_signal=0.0878
  position_bias_removal=0.1020
```

倾向真值覆盖为 3/3 个非空桶；换位探针的原始位置 MAE 为 `0.3882`，IPS 加权后为 `0.2168`；SQLite 重载无字段差异。

## 测试

```bash
python3 -m pytest
```

测试覆盖固定种子确定性、查询族归并、缺失点击保留、仅随机曝光估计、数据库核心表持久化、字段一致重载以及生成数据的完整验收检查。
