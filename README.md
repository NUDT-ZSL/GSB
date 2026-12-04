# 社区调查分区感知物化汇总内核

本项目提供一个本机可反复运行的执行内核：解析分组汇总查询物理计划，把可物化的分桶聚合结果、缓存键、表分区版本向量和依赖索引持久化到 SQLite；批次写入后只失效“社区集合与提交时段谓词都覆盖写入分区”的条目，其余社区/时段继续命中缓存。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 main.py --reset
python3 main.py
python3 -m unittest discover -v
```

第一条命令从固定样例批次 `W01` 开始物化，再依次追加 `W02` 至 `W06`，生成本地数据库 `artifacts/survey_cache.sqlite3` 和完整报告 `artifacts/latest_report.json`。第二条命令不重置数据库，验证进程重启后的缓存加载与命中。

也可以使用模块入口：

```bash
python3 -m survey_kernel --plan plans/survey_plan.json --batches samples/batches \
  --seed 42 --cache-capacity 8 --through-sequence 3
```

保持 `--seed`、`--plan`、`--batches` 与数据库不变时，生成记录、批次顺序、失效集合和最终聚合结果均可重复。

## 命令行参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--plan` | `plans/survey_plan.json` | 物理计划 JSON 文件 |
| `--batches` | `samples/batches` | 批次事件 JSON 文件，或包含多个 JSON 文件的目录 |
| `--db` | `artifacts/survey_cache.sqlite3` | 本地 SQLite 数据库 |
| `--seed` | `42` | NumPy 确定性调查记录生成种子 |
| `--cache-capacity` | `8` | 最多保留的活跃物化条目数；超出时按最近最少访问淘汰 |
| `--initial-batches` | `1` | 全新数据库首次物化前先加载的批次数 |
| `--through-sequence` | 全部 | 仅处理序号不超过该值的批次；用于分段运行和重启验证 |
| `--reset` | 关闭 | 开始前删除既有数据库，便于干净复现 |
| `--report` | `artifacts/latest_report.json` | JSON 报告输出路径 |
| `--print-report` | 关闭 | 同时把完整报告打印到 stdout |

成功时 stdout 输出一行摘要 JSON；计划结构错误等业务错误以 JSON 写入 stderr，并以非零码退出。例如：

```json
{"code":"E_PLAN_STRUCT","message":"partition predicate interval bounds are inverted","node_path":"$.children[0].children[0].partition_predicate.time_range","details":{"start":"2026-03-02T00:00","end":"2026-03-01T00:00"}}
```

## 物理计划格式

`plans/survey_plan.json` 是完整示例。根节点必须位于 `root`、`physical_plan` 或 `plan`，支持 `children`/`inputs`/`nodes` 列表以及 `input`/`child`/`source`/`scan` 等单子节点字段。节点算子名大小写与下划线不敏感，识别常见的 `PartitionScan`、`SeqScan`、`BucketAggregate`、`HashAggregate`、`group_by` 等。

声明表位于顶层 `declared_tables`、`tables`、`catalog` 或 `table_catalog`：

```json
{
  "declared_tables": [{"name": "survey", "columns": ["community", "age_group", "score"]}],
  "root": {
    "op": "BucketAggregate",
    "aggregate_keys": ["community", "age_group", "submit_batch"],
    "output_columns": ["community", "age_group", "submit_batch", "sample_count", "mean_score"],
    "aggregates": [
      {"function": "count", "column": "*", "alias": "sample_count"},
      {"function": "mean", "column": "score", "alias": "mean_score"}
    ],
    "children": [
      {
        "op": "PartitionScan",
        "table": "survey",
        "output_columns": ["community", "age_group", "submit_batch", "submit_time", "score"],
        "partition_predicate": {
          "community_ids": [1, 2],
          "time_range": {"start": "2026-03-01T00:00", "end": "2026-03-02T00:00"}
        }
      }
    ]
  }
}
```

提交时段使用 ISO 时间字符串和半开区间 `[start, end)`。聚合键当前支持 `community`、`age_group`、`submit_batch` 及其常见别名（如 `community_id`、`batch_id`）。

解析器逐节点校验并在 `node_path` 定位以下错误：

- 扫描表未出现在声明表中；
- 分区谓词时段上界小于下界或区间为空；
- 聚合键缺失、重复、不是输出列，或其相对顺序与输出列不一致；
- 聚合别名、输入列或算子不受支持。

任一情况均以 `E_PLAN_STRUCT` 输出到 stderr。

## 批次事件与确定性生成

`samples/batches/batches.json` 示例：

```json
{
  "batches": [
    {
      "batch_id": "W01",
      "sequence": 1,
      "communities": [1, 2],
      "time_slots": [{"start": "2026-03-01T00:00", "end": "2026-03-01T03:00"}],
      "records_per_partition": 24
    }
  ]
}
```

若未给出 `records_per_partition`，每个“社区 × 时段”分区由 NumPy 的派生种子生成 18–32 条问卷记录，年龄段分布和分数分布固定。记录写入同一分区时执行追加，不覆盖历史记录；每个被覆盖分区版本号加一。

也可在事件中给出 `records` 列表直接写入记录。记录需要 `community`、`age_group`、`submit_time`、`partition_time_start`、`partition_time_end`、`score`，可选 `record_id`、`submit_batch`。显式记录与 `records_per_partition` 不能同时使用。

`batch_id` 用于幂等：已应用且签名相同的批次不会再次推进版本；同一 `batch_id` 携带不同内容会返回 `E_STATE_CONFLICT`。

## 缓存键与依赖索引

对每个可物化的分桶聚合节点：

1. 求当前分区版本向量：扫描表内、被该节点分区谓词覆盖的所有分区 `(table, community, time_start, time_end, version)`，排序规范化。
2. 规范化社区集合（去重升序）和提交时段半开区间。
3. 将 `table_version_vector`、`partition_predicate`、`aggregate_keys` 按固定 JSON 序列化后做 SHA-256，得到 `cache_key`。

因此同一条查询在不同社区集合或不同时段谓词下必然得到不同键；同一谓词下若相关分区版本变化，键也会变化。

每个条目同时向 `cache_dependencies` 登记其覆盖的每个分区的物化版本，形成按分区可查询的依赖索引。`cache_index` 报告逐条列出 `cache_key`、谓词、版本向量、依赖分区及物化版本。

## 批次失效规则

批次写入前记录每个被覆盖分区版本，写入后推进。对每个活跃物化条目：

- 只有写入分区的社区属于条目社区集合，且时段区间与条目时段相交时，才可能失效；
- 相交分区已有依赖：原因码为 `PARTITION_VERSION_CHANGED`，报告写入前/后版本以及物化版本；
- 相交分区此前不存在：原因码为 `NEW_PARTITION_IN_PREDICATE`，写入前版本为 0；
- 社区或时段不相交的条目进入 `unaffected_cache_keys`，保持活跃并继续命中。

数据库同时持久化 `survey_partitions`、`survey_records`、`cache_entries`、`cache_dependencies`、`cache_invalidations` 和 `applied_batches`。关闭进程后重新打开数据库即可继续相同版本推进与失效判定。

## 命中校验与一致性核查

执行查询时先按当前版本计算目标键。若找到活跃条目，返回结果前严格校验：

- 条目版本向量与当前覆盖分区版本向量一致；
- 每个依赖分区的物化版本仍等于当前版本；
- 条目规范化谓词完整覆盖当前查询谓词。

校验失败时回退到按原计划重执行，并记录：

- `VERSION_MISMATCH` / `版本不一致`
- `PREDICATE_NOT_COVERED` / `谓词不覆盖`

每轮命中结果都会与“按当前表版本全新执行”的聚合结果逐组键、逐字段比对。报告中的 `consistency` 包含 `cache_key`、`group_key`、`field`、缓存值、全量值，并在 `first_mismatch` 给出首个差异。

## 报告字段

`artifacts/latest_report.json` 包含：

- `plan`：扫描节点、聚合节点、节点路径、谓词与聚合键顺序；
- `batch_stream`：规范化后的固定批次事件及签名；
- `rounds`：每轮各节点 `hit`/`fallback`/`miss`、回退原因码与返回结果；
- `batch_invalidations`：每批实际失效键、未受影响键、期望失效键及是否吻合；
- `invalidations_by_community`：按社区分组列出依赖表分区、物化版本、写前/写后版本与原因；
- `community_summary`：按社区汇总命中数、回退数、未命中数和失效条目数；
- `cache_index`：最终缓存键、版本向量与依赖分区对照清单；
- `cache_evictions`：容量淘汰记录；
- `consistency`：与全量基线的比对结果和首个不一致；
- `state`：批次、分区、记录和活跃缓存条目状态。

样例批次下可观察到：

- `W02` 只失效社区 1（两个时段谓词条目）和社区 2；
- `W03` 只失效社区 3 的全量条目，社区 4 第一天的条目不受第二天写入影响；
- `W04` 失效社区 1 全量条目和社区 3 全量条目，社区 1 第一天条目仍命中；
- `W06` 对同一社区/时段分区二次写入，版本从 1 推进到 2，原因为 `PARTITION_VERSION_CHANGED`。

## 验收命令

```bash
# 干净跑完整批次流，确认局部失效、全量比对无差异
python3 main.py --reset --seed 42 --cache-capacity 8

# 重启后重新加载 SQLite，所有可复用条目应命中
python3 main.py --seed 42 --cache-capacity 8

# 分段追加，验证重启前后的失效判定一致
python3 main.py --reset --through-sequence 2
python3 main.py --through-sequence 6

# 完整自动化测试
python3 -m unittest discover -v
```
