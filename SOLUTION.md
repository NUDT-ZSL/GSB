# 题库结构代次发布裁决内核

本项目用 Python 3 标准库与内置 `sqlite3` 实现“结构变更流水 → 代次目录 → 逐查询裁决 → 业务取数 → 影响账目”的端到端批处理。无需第三方包或外部服务。

## 交付入口

```bash
python3 main.py generate --preset smoke --out data/generation_audit/smoke
python3 main.py run --input-dir data/generation_audit/smoke --output-dir artifacts/generation_audit/smoke --verify --workers 4
python3 main.py verify --output-dir artifacts/generation_audit/smoke --input-dir data/generation_audit/smoke
python3 main.py lookup --output-dir artifacts/generation_audit/smoke --query-id Q-000001
python3 -m unittest discover -s tests -v
bash run_all.sh
```

满载确定性数据可由 `--preset full` 生成：10,000 条变更、400 个代次、120,000 条查询请求、819,980 条提交记录、380,000 条队列条目和 20 条核心维度记录，基础表总行数恰为 1,200,000。固定种子为 `20261212`，重复生成结果一致。

`scripts/run_acceptance.py` 会按档生成数据、运行流水线、执行独立校验并写出 `acceptance_report.json` 与 `acceptance_report.md`：

```bash
python3 scripts/run_acceptance.py --tiers smoke --generate --workers 4
python3 scripts/run_acceptance.py --tiers full --generate --workers 8
```

## 输入约定与自动发现

`run --input-dir` 会按文件名和记录字段角色自动发现以下文件；同时支持题面中的中文文件名和英文规范名：

| 角色 | 生成器文件名 | 兼容名称 |
| --- | --- | --- |
| 结构变更流水 | `结构变更流水.jsonl` | `schema_changes.jsonl`、`changes.jsonl` |
| 代次发布清单 | `代次发布时刻清单.jsonl` | `generations.jsonl`、`releases.jsonl` |
| 查询请求 | `查询请求清单.jsonl` | `queries.jsonl`、`query_requests.jsonl` |
| 提交记录 | `提交记录.jsonl` | `submissions.jsonl`、`submission_records.jsonl` |
| 队列条目 | `处理队列条目.jsonl` | `queue_entries.jsonl`、`queues.jsonl` |
| 维度记录 | `评测维度记录.jsonl` | `dimension_records.jsonl` |
| 初始目录 | `初始对象目录.json` | `initial_catalog.json`、`base_schema.json` |

查询请求使用结构化 JSON：`query_id`、`accepted_at`、`object`、`group_by`、`aggregations`、`filters`、`order_by`。加载器也兼容中文字段别名、嵌套 `spec/request` 和受限 SQL 文本中的列引用提取。

## 核心裁决语义

1. **代次绑定**：代次按 `(released_at, generation_seq)` 排序；查询受理时刻 `t` 绑定满足 `released_at <= t` 的最新代次。受理时刻恰等于发布时刻时包含该代次，不使用严格小于。
2. **同刻多变更**：同一时刻的变更按流水 `seq`/`change_id` 稳定排序，并按代次原子应用；因此同一对象在同一时刻出现两条变更时，目录和拦截依据仍唯一。
3. **目录推演**：初始目录、`add_column`、`rename_column`、`drop_column`、`add_table`、`rename_object` 和 `add_not_null_constraint` 被重放为按代次有效的名称区间。每个代次写出完整 `generation_catalogs.jsonl`，覆盖当时全部对象与列。
4. **改名口径分离**：
   - 改名生效代次之前，旧名映射到同一物理列并可执行；
   - 改名生效代次及之后，引用旧名拒绝为 `E_COLUMN_RENAMED_OLD_NAME`，依据为改名变更号；
   - 引用新名在该代次可解析到同一物理列并正常取数。
5. **新增列边界**：新列在其新增代次的发布时刻即可见；更早受理的查询引用该列时拒绝为 `E_COLUMN_NOT_YET_ADDED`，依据为新增变更号。
6. **删除列**：删除生效代次及之后引用该列的查询一律拒绝为 `E_COLUMN_DROPPED`，依据为删除变更号，不会放出执行。
7. **非空约束前置条件**：建库后统计约束列空值数；若新增 `NOT NULL` 约束对应数据仍有空值，则绑定到该代次及以后且引用该列的查询拒绝为 `E_NOT_NULL_PRECONDITION_FAILED`，依据为约束变更号并携带空值计数。前置条件成立时不拦截。
8. **唯一主依据**：一条查询可能命中多个问题时，按确定性类别优先级和变更号选择 `blocking_change_id`；所有依据保存在 `basis_change_ids`。影响账目中的 `blocked_request_count` 与逐查询裁决中该变更的主拦截数严格一致。

## 业务取数与队列对应

提交统计默认使用物化的 `submission_fact`：

```sql
submission_record s
JOIN queue_entry q
  ON q.submission_id = s.submission_id
 AND q.batch_no = s.batch_no
WHERE q.correspondence_ok = 1
  AND q.status = 'PROCESSED'
```

孤儿队列、批号不匹配、状态非 `PROCESSED` 或 `correspondence_ok=0` 的对应关系不会进入统计。查询中的逻辑列名先按绑定代次解析为稳定物理存储键，再生成参数化 SQLite SQL；空过滤结果返回 `group_rows: []`，`SUM` 等聚合为 0 的分组由 `GROUP BY` 保留，不使用 `HAVING > 0` 过滤。

## 输出产物

- `adjudications.jsonl`：每个查询请求一行，含绑定代次、目录引用、状态、拒绝类别、主依据变更号、全部依据和解析列。
- `query_results.jsonl`：仅可执行请求，含逐分组行、行数、实际 SQL 与参数。
- `query_lookup.jsonl`：按唯一 `query_id` 保存首次裁决，支持题库组按查询号回查。
- `generation_catalogs.jsonl`：每个代次的完整对象/列目录。
- `change_impact.jsonl`：每条变更一行，含对象、操作、主拦截请求数、拦截查询号、全部受影响查询链接和对象。
- `impact_account.json`：按变更号归并的兼容影响账目汇总与一致性规则。
- `rejection_summary.json`：拒绝类别和变更号计数。
- `verification_report.json`：独立校验结果；`run --verify` 会复算裁决完整性、重复查询一致性、场景期望、账目一致性和抽样 SQL 重跑。
- `adjudication.sqlite3`：事实表、索引、裁决表和影响关系表，也供 `lookup` 命令回查。
- `run_metrics.json`：端到端墙钟、进程峰值 RSS、分阶段耗时、计数和三组资源阈值判定。

## 性能设计

- JSONL 流式读取，不把 120k 查询或 120 万事实行整体保留在 Python 对象中。
- 事实数据批量写入 SQLite，建立面向过滤/分组的复合索引，并物化有效提交—队列对应关系。
- 目录使用事件区间和二分绑定，不对每条查询重放全部变更。
- 影响关系写入 SQLite 关联表，再按变更号流式导出，避免在内存中维护多份巨大账目。
- `--workers N` 提供进程内线程并行执行只读查询；主线程仍按输入顺序写出裁决和账目，保证结论顺序与重复查询一致性。默认 `1`；满载基线验收使用 `--workers 8`。

## 已执行验证

- `python3 -m unittest discover -s tests -v`：手工最小契约测试覆盖精确发布边界、同刻三变更、改名新旧口径、删列、未来列、无效队列对应、零值分组保留和空结果。
- `bash run_all.sh`：编译、单元测试和 Smoke 验收全部通过；最终 Smoke 档 1,200 查询在默认 8 线程下约 1.2 秒、峰值约 64 MiB，三组资源阈值均通过。
- Full 档（120,000 查询、400 代次、10,000 变更、1,200,000 基础行）独立校验为 `verification_report.json: ok=true, check_count=110348, failed_count=0`；120,000 条裁决、112,000 个唯一查询号、10,000 条变更账目和 110,322 条可执行结果全部对齐。
- Full 档 `--workers 8` 在较空闲时实测约 96.5 秒、峰值 RSS 约 355–370 MiB；在同机其他满载任务竞争时，正式验收脚本仍以 174.2 秒、355.2 MiB 通过 `artifacts/generation_audit/full_acceptance_report.json` 的 180 秒/384 MiB 基线门限。
- 串行低内存 profile（`--workers 1`，`MALLOC_ARENA_MAX=2`，调小 SQLite 缓存）完整处理 Full 档用时约 206.7 秒并通过同一套 110,348 项校验；该 profile 的峰值 RSS 约 264 MiB，说明可通过并发度和缓存参数在时间/内存间退让，但默认 8 线程配置已优先满足主基线组合。
