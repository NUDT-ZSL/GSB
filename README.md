# 遥测分区查询裁剪与审计内核

本项目从零实现一个可反复运行的本机查询裁剪内核。它按站点与日期裁剪 SQLite 遥测分区，解释每个 SQL 过滤谓词能否下推到扫描算子，逐分区记录过滤流水账，并用不裁剪、不下推的全量扫描作为独立基准逐行核对结果。

实现只依赖 Python 3 标准库中的 `sqlite3`、`json`、`argparse`、`unittest` 等，不需要安装第三方包。

## 分区与数据布局

固定样本已经生成在仓库中：

```text
data/
  partitions/
    PS001/
      2026-10-01.sqlite
      ...
      2026-11-30.sqlite
    ...                         # PS001 ~ PS006
  inspections/
    PS001.sqlite                # 每站一个巡检记录库
    ...
  sample_manifest.json
```

遥测分区编号为 `<station_id>/<YYYY-MM-DD>`，每个分区库包含：

```sql
CREATE TABLE telemetry (
    station_id TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    level_m REAL NOT NULL,
    flow_m3s REAL NOT NULL,
    device_status TEXT NOT NULL
);
```

巡检库按站点存放：

```sql
CREATE TABLE inspection_records (
    station_id TEXT NOT NULL,
    inspected_at TEXT NOT NULL,
    anomaly_flag INTEGER NOT NULL,
    note TEXT
);
```

当前样本覆盖 6 个站点、2026-10-01 至 2026-11-30，共 366 个分区、35,136 行遥测和 4,392 条巡检记录。生成过程是确定性的，可随时复核：

```bash
python3 generate_sample_data.py --force
```

生成器也支持自定义范围、站点和采样间隔：

```bash
python3 generate_sample_data.py \
  --start 2026-10-01 --end 2026-11-30 \
  --stations PS001,PS002,PS004 \
  --interval-minutes 15 --force
```

## 查询入口

示例查询 `examples/query.sql` 使用两个运行时占位符：

- `:window_start` / `:window_end`：注入外部时间窗口。
- `:station_ids`：注入外部重点站点列表。

站点列表文件 `examples/stations_focus.txt` 每行一个站点，`#` 开头为注释。仅含注释或空白的 `examples/stations_empty.txt` 表示空列表。

运行查询：

```bash
python3 query_telemetry.py \
  --query examples/query.sql \
  --window-start 2026-11-30T22:00:00 \
  --window-end 2026-11-30T23:59:59 \
  --stations examples/stations_focus.txt \
  --partitions data/partitions \
  --inspections data/inspections \
  --audit-db data/audit/query_audit.sqlite \
  --report-out artifacts/last_query.json
```

命令把完整 JSON 报告写到标准输出，同时可写入 `--report-out` 指定文件。`--generate-sample-if-missing` 可在分区目录缺失时先自动生成固定样本。

也可以用程序接口：

```python
from drainage_pruning import QueryKernel, QueryRequest

kernel = QueryKernel(
    partitions_dir="data/partitions",
    inspections_dir="data/inspections",
    audit_db="data/audit/query_audit.sqlite",
)
report = kernel.execute(
    QueryRequest(
        query_sql=open("examples/query.sql", encoding="utf-8").read(),
        window_start="2026-11-30T22:00:00",
        window_end="2026-11-30T23:59:59",
        station_ids=["PS001", "PS002", "PS004"],
    )
)
print(report["consistency"])
```

## 裁剪与下推规则

扫描键只有两列：`station_id` 和 `collected_at`。解析器拆出 WHERE 顶层的 `AND` 谓词后逐个给出决策：

- 采集时刻比较、`BETWEEN` 可下推。
- 站点等值、`IN` 可下推；`:station_ids` 会展开为运行时列表。
- 含 `AVG/SUM/COUNT/MIN/MAX` 等聚合的谓词标记为 `跨分区聚合值`。
- 引用 `device_status/status/state/anomaly_flag` 等列的谓词标记为 `状态列`。
- `level_m`、`flow_m3s` 等其他分析列标记为 `引用非扫描列`。

不可下推谓词不会被丢弃：原始 SQL 仍由扫描后的 SQLite 关系执行器求值。可下推谓词同时改写为参数化扫描过滤，并逐行应用。

报告中的 `predicates` 提供：

- `raw_text`：原始谓词文本。
- `pushable` / `decision`：是否下推。
- `block_reason` / `reason_code` / `blocking_detail`：阻挡原因。
- `rewritten_expression` / `parameters`：扫描算子可用的参数化改写。

## 分区裁剪规则

1. 外部时间窗口与分区日期区间无交集时裁剪。
2. 分区站点不在运行时站点列表时裁剪。
3. 窗口与站点均命中时保留分区。
4. 窗口起点等于分区日期 `00:00:00` 时，输出 `start` 边界命中；终点达到该分区 `23:59:59` 时，输出 `end` 边界命中。
5. 运行时窗口覆盖的日期若没有对应文件，仍生成一个“缺失分区”扫描项，输入/输出均为 0，不做静默跳过。
6. 同一分区内所有行都被运行时或下推过滤剔除时，仍然计入扫描分区，并标记 `all_rows_filtered: true`；统计中的 `all_rows_filtered_after_scan` 单独计数，不计入裁剪。
7. 站点列表为空时短路：`scanned_ids` 为空、结果集为空、不读取历史分区；诊断码为 `empty_station_list`，与 `no_matching_partitions` 明确区分。

裁剪结果同时给出 `prune_reason` 与 `prune_basis`。主要裁剪原因码为：

- `station_not_in_runtime_list`
- `date_outside_runtime_window`
- `empty_station_list`

## 扫描流水账与统计

每个扫描分区至少有一个 `partition_scan` 算子，随后按流水线记录：

- `runtime_time_window_filter`
- `runtime_station_list_filter`
- 每个可下推 SQL 谓词的 `pushdown_predicate_filter`

每个算子包含 `input_rows`、`filter_hit_rows`、`output_rows`、关联谓词序号和参数。缺失分区同样产生全零算子记录。

`stats` 包含裁剪前后分区数、扫描行数、下推后行数、最终查询结果行数，以及每组缩减的绝对量和比例。例如固定样本两小时窗口的典型结果为：

- 裁剪前 366 个分区、35,136 行。
- 扫描 3 个分区、288 行。
- 下推后 24 行，最终查询结果 18 行。
- 分区与扫描行缩减均为 99.180328%。

## 全量基准与一致性核对

裁剪路径执行完毕后，内核独立读取全部历史分区，不做分区裁剪，也不使用扫描流水账，把全部遥测和巡检数据装入独立内存 SQLite，直接执行同一原始查询。基准会应用同一外部窗口和站点列表作为运行时作用域，但保留 SQL 中的所有残余谓词。

两套结果按 `(station_id, collected_at)` 排序后逐行、逐列比较：

- 一致时输出 `consistency.consistent: true`、比较行数和结果摘要。
- 不一致时输出首个不一致行序号、差异类型、`partition_id` 和 `divergent_predicate`。
- 若行由下推谓词误裁，`divergent_predicate` 为对应谓词原文；若由运行时边界或站点列表误裁，则为 `runtime_time_window` 或 `runtime_station_list`。

空站点列表是业务短路情形，一致性状态为 `empty_station_list_short_circuit`。

## 审计账目库

每次查询以 `query_id` 写入 `--audit-db` 指定的 SQLite 账目库，包括：

- `query_runs`
- `predicate_decisions`
- `partition_decisions`
- `operator_metrics`
- `boundary_hits`

查询结束会输出 `query_id`。按标识回看：

```bash
python3 query_audit.py \
  --audit-db data/audit/query_audit.sqlite \
  --query-id <query_id>
```

或：

```bash
python3 query_telemetry.py \
  --audit-db data/audit/query_audit.sqlite \
  --show-query-id <query_id>
```

列出最近查询：

```bash
python3 query_audit.py --audit-db data/audit/query_audit.sqlite --list
```

回看结果包含原始完整报告及 `replay.predicates`、`replay.partitions`、`replay.operators`、`replay.boundary_hits` 的规范化明细。

## 验收测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 时间与站点谓词提取、三种阻挡原因。
- 日期首尾边界保留与端点输出。
- 空站点列表短路及可识别诊断。
- 缺失日期分区零行扫描。
- 扫后全滤分区计入扫描数。
- 首个不一致行、分区和分歧谓词定位。
- 审计账目写入与按查询标识回放。

