# 汛期闸站共享扫描内核运行手册

本目录实现一套仅依赖 Python 标准库的本地内核，用于把 14 个闸站调度查询合并为一次共享扫描，同时保留每个查询自己的时间窗、闸站分组和告警码过滤语义，并按 stage、槽位和逻辑时刻调度、局部重试和隔离异常分区。

## 快速运行

```bash
# Linux/WSL Ubuntu，Python 3.10+；当前开发验证环境为 Python 3.14
bash scripts/run_demo.sh
```

脚本会：

1. 用固定种子 `20260715` 重新生成 `samples/flood_batch` 干净批次和 `samples/flood_corrupt` 异常批次。
2. 生成物理计划和独立全量扫描基准。
3. 运行无故障共享扫描，并与基准逐查询、逐分组比对。
4. 注入偏斜扫描分片首次失败、聚合 bucket 首次失败，验证局部重试和零结果差异。
5. 注入永久任务失败，并运行三类解析异常样本。
6. 运行 `python -m unittest discover -s tests -v`。

所有主要产物写入 `artifacts/flood_kernel/`。

## 手动命令

```bash
python -m flood_gate_kernel.cli generate --root samples/flood_batch --seed 20260715
python -m flood_gate_kernel.cli generate --root samples/flood_corrupt --seed 20260715 --corrupt

python -m flood_gate_kernel.cli plan \
  --root samples/flood_batch \
  --output artifacts/flood_kernel/plan.json

python -m flood_gate_kernel.cli baseline \
  --root samples/flood_batch \
  --output artifacts/flood_kernel/baseline.json

python -m flood_gate_kernel.cli run \
  --root samples/flood_batch \
  --output artifacts/flood_kernel/shared_clean.json \
  --compare-baseline artifacts/flood_kernel/baseline.json \
  --results-csv artifacts/flood_kernel/results_clean.csv \
  --report-md artifacts/flood_kernel/report_clean.md

python -m flood_gate_kernel.cli compare \
  --baseline artifacts/flood_kernel/baseline.json \
  --shared artifacts/flood_kernel/shared_clean.json \
  --output artifacts/flood_kernel/comparison_clean.json

python -m unittest discover -s tests -v
```

## 样本与列序

干净批次由 `flood_gate_kernel/generator.py` 的 `FixedRng(20260715)` 确定性生成；重复运行会覆盖生成同名文件，查询定义和 CSV 字节稳定。

- 查询定义：`samples/flood_batch/queries.json`，共 14 个查询 `Q01`–`Q14`。
- 分区索引：`samples/flood_batch/partition_index.json`，包含每个分区行数、闸站基数、闸站频次和 split 文件。
- 遥测分区：`samples/flood_batch/telemetry/dt=YYYY-MM-DD/hour=HH/telemetry-{shard:03d}.csv`。
- 开闸分区：`samples/flood_batch/opening/dt=YYYY-MM-DD/hour=HH/opening-{shard:03d}.csv`。
- 遥测列序固定为：
  `record_id,station_id,observed_at,water_level_m,gate_position_m,alarm_code,quality_flag`。
- 开闸列序固定为：
  `confirm_id,station_id,confirmed_at,open_degree_m,operator_id,confirm_status`。
- 样本覆盖 2026-07-15 00:00 至 2026-07-17 12:00 的 60 个小时分区、18 个闸站和 7 个闸站分组。
- `2026-07-16 14:00` 遥测分区有 3200 行并物理拆成 4 个 800 行 split；普通分区中位数约 63 行，偏斜比约 50.8 倍。

异常批次 `samples/flood_corrupt` 额外包含：

- `telemetry-bad-gate.csv`：`gate_position_m=NOT_A_NUMBER`。
- `telemetry-bad-time.csv`：时间戳为 `2026/07/16 11:42:00`。
- `telemetry-missing-gate.csv`：缺少 `gate_position_m` 列。

## 语义正确性边界

每个查询的完整谓词保存在 `queries.json` 的 `telemetry_predicate` 和 `opening_predicate` 中，是 `all/any/field/op/value` AST。

共享扫描计划不是把所有条件简单做一个宽松 `AND`，而是：

1. 抽取每个查询在同一扫描算子上的完整谓词、投影列、分组键和聚合表达式。
2. 用规范化 JSON 签名标注跨查询完全相同的公共子句，以及每个查询独有的子句；同时输出时间窗、闸站集合、告警码集合的相交边和相交组。
3. 对同一 source 的 14 个完整查询谓词取析取，生成 `merged_predicate = OR(Q1.predicate, ..., Q14.predicate)`；投影列取固定 schema 顺序下的并集。
4. 共享扫描只负责读取一次分区并输出“至少满足一个查询”的候选行。
5. 在共享输出上，对每个仍可信的查询重新执行它自己的完整原始谓词，再按 `(query_id, station_id, window_id)` shuffle 聚合。

因此合并谓词只可能是候选超集；最终分流集合与该查询独立全量扫描时的过滤集合严格一致。测试会把共享各查询分流行数与基准分组中的 `telemetry_row_count`、`opening_count` 求和逐项核对。

聚合指标：

- `water_level_mean`：分流遥测行 `water_level_m` 的 Decimal 均值，输出保留 4 位小数。
- `alarm_count`：查询指定 `alarm_codes` 时统计这些告警码；未指定时统计 `A01/A02/A03`。
- `opening_count`：满足开闸查询谓词（含 `confirm_status=CONFIRMED`）的确认记录数。
- 结果按 `station_id`、`window_id` 排序；比对也按该顺序建立分组键，并记录首个不一致分组。

## Stage 与调度

最终运行 JSON 的 `stages` 和 `schedule_sequence` 给出完整审计。

- `STAGE_SCAN_TELEMETRY`：63 个遥测 split/行段任务。
- `STAGE_SCAN_OPENING`：60 个开闸 split 任务。
- `STAGE_AGG_TELEMETRY`：按分流行数和目标 500 行/bucket 动态生成 12 个 shuffle bucket。
- `STAGE_AGG_OPENING`：4 个 shuffle bucket。
- `STAGE_MERGE_QUERY`：1 个查询结果装配任务。

每个任务占用 1 个槽位，逻辑耗时按 `ceil(load_rows / 200)` 个逻辑时刻估算。调度器使用半开区间 `[start,end)` 做事件推进，保证：

- 任一逻辑时刻重叠任务数不超过 `--slots`（演示为 4）。
- 父 stage 所有尝试结束后，子 stage 才开始。
- 每条 schedule 记录包含 `sequence`、`stage_id`、`task_id`、`partition_id`、`split_id/bucket`、`attempt`、`slots_used`、`start_logical_time`、`end_logical_time`、状态和读取行数。
- `schedule_audit` 同时校验槽位峰值和 stage 屏障。

偏斜分区拆分依据写入每个 stage 的 `skew_partitions`：行数、中位数、偏斜比、闸站基数、最大热点闸站、目标每任务行数和建议 split 数。高行分区按目标行数拆成多个任务，使单任务逻辑耗时和失败爆炸半径可控；shuffle 仍按分组键稳定哈希，避免某个闸站分组固定绑定单个聚合任务。

## 重试与不可信隔离

故障通过 `--fault` 传入 JSON 数组，可重复传入。示例：

```bash
--fault '{"target":"task_id","task_id":"SCAN_TELEMETRY:T_20260716H14:telemetry-001","fail_attempts":1}'
```

支持的 target：

- `task_id`：精确任务。
- `stage_id`：整个 stage。
- `stage_kind`：如 `scan_telemetry`、`agg_telemetry`。
- `partition`：按 `partition_id`，可加 `source`。
- `partition_split`：按 `partition_id` + `split_id`。
- `agg_bucket`：按 `source` + `bucket`。

`--retry-limit N` 表示最多重试 N 次（首次执行 + N 次重试）。重试记录在 `retry_records`，包含原任务、失败原因、受影响分区/split、归属查询、下游 stage/task、重试序号、重试逻辑时刻和最终状态。调度序列中同一任务的每次尝试都有独立记录；测试断言除失败任务外所有任务只有一次尝试。

永久失败或解析异常按分区/文件和查询时间窗、闸站集合归属：

- 干净批次永久失败 `T_20260715H00/telemetry-000`：归属 `Q01/Q05/Q10`，这三个查询标记 `untrusted`，其余 11 个查询正常输出并与基准一致。
- 异常批次三个坏 split：分别归属 `Q01/Q10`、`Q08/Q11`、`Q12`；共享运行与独立基准得到相同的 5 个不可信查询，其余 9 个查询的 60 个分组零差异。

## 产物说明

- `plan.json`：物理计划、谓词标注、共享计划、相交组、stage 计划和扫描任务。
- `baseline.json` / `baseline_corrupt.json`：逐查询独立全量扫描基准。
- `shared_clean.json`：无故障共享运行，内含 `comparison`、`schedule_sequence`、`reuse_account`、`stages`、`trust`。
- `shared_scan_retry.json` / `shared_agg_retry.json`：瞬时故障局部重试场景。
- `shared_permanent_failure.json`：重试耗尽隔离场景。
- `shared_corrupt.json`：解析异常隔离和基准比对。
- `results_*.csv`：逐查询、逐闸站、时间窗的扁平结果。
- `report_*.md`：人读报告，含结果表、复用账目、stage、偏斜说明、重试和完整调度表。
- `comparison_clean.json`：独立 `compare` 入口的差异与调度审计。

## 验收核对

```bash
python -m unittest discover -s tests -v
python -m flood_gate_kernel.cli compare \
  --baseline artifacts/flood_kernel/baseline.json \
  --shared artifacts/flood_kernel/shared_clean.json \
  --output /tmp/comparison.json
cat /tmp/comparison.json
```

预期：测试 8 项全部通过；干净场景 `comparison.status="match"`、`difference_count=0`、`compared_groups=102`；所有场景 `schedule_audit.valid=true`；重试场景 `only_failed_tasks_retried=true`；异常场景可信分组差异为空。
