# 冰雕预览任务分区交换与全局索引维护内核

这是一个仅依赖 Python 标准库和 SQLite 的确定性演练内核，用固定种子样本重现：

- 日期分区临时表与目标分区的结构差异；
- 分区交换后全局唯一索引的漏失、重复和孤儿条目；
- 按 `(part_no, version)` 检索时的漏行、重复行与全表扫描回退；
- 批次内部及跨分区唯一键冲突；
- 交换中途失败后，依据事务日志逐条恢复分区、索引和目录元数据。

SQLite 没有数据库原生的声明式分区交换，因此本项目用“日期分区物理表 +
`partition_catalog` 分区目录 + `preview_index` 全局索引清单”模拟生产行为。
全局唯一索引的真实 SQLite 唯一索引名为 `idx_preview_global_unique`，查询路径
使用 `EXPLAIN QUERY PLAN` 实测。

## 快速开始

```bash
python3 main.py run --seed 42
```

默认输出：

- 主数据库：`data/ice_exchange.db`
- 回滚演练数据库：`data/rollback/rollback_work.db`
- 快照与事务日志：`data/snapshots/seed_42/`
- 完整报告：`data/snapshots/seed_42/report.json`

`stdout` 输出稳定排序的 JSON；加 `--pretty` 可缩进显示。完整链路依次执行装载
校验、冲突检测、交换、索引故障识别与重建、可见性快照、访问路径对比和失败
回滚核验。

## 常用命令

```bash
python3 main.py run --seed 42 --pretty
python3 main.py validate --seed 42
python3 main.py conflicts --seed 42
python3 main.py exchange --seed 42
python3 main.py snapshot --seed 42
python3 main.py access-path --seed 42
python3 main.py rollback --seed 42
python3 main.py generate --seed 42
python3 -m unittest discover -s tests -v
```

各独立的阶段命令都会从固定种子基线重新初始化数据库，保证单独重放结果一致。

`--healthy-exchange` 可关闭索引故障注入，用于观察健康交换对照。

## 固定种子样本

默认目标分区为 `2025-12-15`，活动分区为 `2025-12-13`、`2025-12-14`、
`2025-12-15`。样本包含：

- `batch_20251215_ok`：结构一致、无冲突的正常批次；
- `batch_20251215_bad_type`：`version` 声明为 `TEXT`；
- `batch_20251215_boundary`：边界 CHECK 被放宽，数据跨到 12-14/12-16；
- `batch_20251215_conflicts`：批内 `ICE-3001:1` 重复，并与 12-14 分区已有
  `ICE-1011:1`、`ICE-2006:1` 冲突；
- `batch_20251220_outside`：目标日期不在分区目录内。

默认交换批次会确定性注入三类全局索引故障：

- `ICE-1002:1`：旧索引条目与更新后条目同时保留，检索返回两行；
- `ICE-2002:1`：新数据存在但索引条目漏失，检索漏行；
- `ICE-3001:1`：旧数据已被替换但索引条目残留，成为孤儿条目。

索引重建后，21 个活动键全部通过 `(part_no, version)` 唯一索引直接命中。

## 报告与快照

`report.json` 的主要字段：

- `structure_validation`：目标定义、逐批列类型、NOT NULL、默认值、CHECK 和本地
  唯一约束差异，以及越界记录；
- `partition_exchange`：交换操作日志、前后分区行、落地检查；
- `global_index_maintenance`：交换前后索引条目、失效条目、重建明细、唯一冲突；
- `visibility`：提交前、提交后、重建后的逐键检索快照与不一致键；
- `conflict_detection`：批内重复、跨分区冲突、来源批次与处置建议；
- `access_path_comparison`：交换前、交换后、重建后的查询计划、扫描行数和全表
  扫描回退清单；
- `failure_rollback`：模拟崩溃点、事务日志、逐条恢复核验与未恢复条目；
- `conclusions`：本次交换是否落地、索引是否修复、可见性和回滚是否通过。

同目录还保存独立快照文件：`partitions_before.json`、`partitions_after.json`、
`global_index_before.json`、`global_index_after.json`、
`global_index_after_rebuild.json`、`visibility_before.json`、
`visibility_after.json`、`visibility_after_rebuild.json` 及访问路径快照。

## 退出码

| 业务码 | 退出码 | 含义 |
|---|---:|---|
| `E_USAGE` | 2 | 命令行参数非法 |
| `E_BATCH_NOT_FOUND` | 11 | 指定批次不存在 |
| `E_BATCH_OUT_OF_BOUNDS` | 12 | 目标分区越界 |
| `E_SCHEMA_MISMATCH` | 13 | 列类型或约束声明不一致 |
| `E_BOUNDARY_VIOLATION` | 14 | 分区边界或数据日期越界 |
| `E_UNIQUE_CONFLICT` | 15 | 批内或跨分区唯一键冲突 |
| `E_PARTITION_NOT_FOUND` | 16 | 目标活动分区缺失 |
| `E_INVALID_SEED` | 17 | 种子超出范围 |
| `E_BATCH_NOT_STAGED` | 18 | 临时表缺失 |
| `E_ROLLBACK_MISMATCH` | 20 | 回滚核验不一致 |
| `E_INDEX_REBUILD_FAILED` | 21 | 索引重建后未通过直接命中 |
| `E_VISIBILITY_MISMATCH` | 22 | 重建后可见性仍不一致 |

运行中遇到业务错误时，`stderr` 首行包含业务码，随后输出一行 JSON 明细。

## 确定性保证

数据库每次从零重建；所有行、索引和报告均使用固定键排序；报告不写入时间戳，
并附带 `report_sha256`（对不含该字段的报告内容计算）。同一命令、同一种子和
同一组路径重复执行时，`stdout`、报告和快照文件逐字节一致。
