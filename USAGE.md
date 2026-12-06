# 古籍扫描批次核验内核使用说明

本项目使用 Python 3 标准库（`sqlite3`、`argparse`、`json` 等）实现，不依赖第三方包，也不需要启动外部服务。

## 目录

- `archive_verify.py`：主命令入口。
- `archive_audit/kernel.py`：输入规范化、页级覆盖、归属裁决、任务核验和故障迁移纯计算内核。
- `archive_audit/storage.py`：SQLite schema、按批次事务提交、断点续跑和查询视图。
- `archive_audit/coverage_checker.py`：独立覆盖检查器，使用单独的逐页集合运算复算。
- `coverage_checker.py`：独立检查器命令入口。
- `samples/`：可直接运行的四类 JSON 样本。
- `tests/`：`unittest` 回归测试。
- `scripts/acceptance_check.py`：人工构造错误调度、故障迁移和变更增量的端到端验收脚本。

## 快速运行

在项目根目录执行：

```bash
python3 archive_verify.py run \
  --batches samples/batches.json \
  --replicas samples/replicas.json \
  --tasks samples/tasks.json \
  --events samples/events.json \
  --db archive_audit.db

python3 coverage_checker.py \
  --batches samples/batches.json \
  --replicas samples/replicas.json \
  --db archive_audit.db

python3 archive_verify.py conflicts --db archive_audit.db
python3 archive_verify.py recommendations --db archive_audit.db
python3 archive_verify.py query --db archive_audit.db --batch B-002 --show-pages
python3 archive_verify.py query --db archive_audit.db --cluster C-WEST --format json
```

测试与验收：

```bash
python3 -m unittest discover -s tests -v
python3 scripts/acceptance_check.py
```

## 输入 JSON 契约

四个参数均接受顶层数组，或包含对应列表键（如 `batches`、`replicas`、`tasks`、`events`）的对象。副本分布还兼容 `clusters[].nodes[]` 嵌套结构。

### 批次清单 `batches.json`

```json
{
  "batch_id": "B-002",
  "title": "周易·乾卦",
  "declared_page_count": 10,
  "change_event_id": "BATCH-ADD-B002"
}
```

- 未提供显式页号时，声明页号按 `1..declared_page_count` 解释。
- 也可用 `page_numbers` 或 `expected_pages` 给出显式页号集合。
- 副本页号超出声明页号范围、或批次自身声明数与显式页号数冲突时，标记 `data_defect=true`，作为数据缺陷单独处置，不把该不一致简单归类为普通缺页。
- 副本只覆盖声明页号的一个合法子集时，属于页级覆盖不足，不是数据缺陷。

### 副本分布 `replicas.json`

```json
{
  "replica_id": "R-B002-EAST-NE1-FULL",
  "batch_id": "B-002",
  "cluster_id": "C-EAST",
  "node_id": "N-E1",
  "pages": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
  "change_event_id": "COPY-CHG-B002-EAST-FULL"
}
```

- `pages` 是该节点持有的页号列表；同一页在不同节点或记录中出现会形成多个副本。
- `replica_total` 按副本页条目计数，用于归属平局时的“副本总量”排序。
- `change_event_id` 用于把后续历史变更追溯到副本补齐或变化事件。

### 调度记录 `tasks.json`

```json
{
  "task_id": "T-B002-WEST-ERR",
  "batch_id": "B-002",
  "cluster_id": "C-WEST",
  "node_id": "N-W1",
  "status": "running",
  "progress_pages": 4
}
```

支持 `processed_pages`、`progress` 等进度别名。同一批次的任务结论和冲突清单始终按 `(batch_id, task_id)` 稳定排序。

### 节点事件 `events.json`

```json
{
  "event_id": "EVT-20261206-NODE-W1-FAIL",
  "event_type": "node_failure",
  "node_id": "N-W1",
  "cluster_id": "C-WEST",
  "status": "active",
  "occurred_at": "2026-12-06T08:15:00+08:00"
}
```

恢复事件使用 `node_recovery`/`node_online` 或 `status=recovered/resolved`。内核按时间顺序计算当前掉线节点；故障后覆盖会排除掉线节点上的副本，并保留名义覆盖与故障后有效覆盖两组数值。

## 裁决规则

1. 对每个批次建立 `页号 -> 持有集群集合` 映射。
2. 每个集群输出覆盖页数、完整度、持有页、声明缺口、范围外页号、副本总量和节点。
3. 归属排序：
   - 存在完整覆盖声明页的集群时，优先选择完整副本集群；多个完整集群再按副本总量降序、集群 ID 字典序裁定。
   - 无单一完整集群时，按 `可覆盖页数降序 -> 副本总量降序 -> 集群标识字典序` 选择。
   - `ownership_basis` 为 `SINGLE_CLUSTER_FULL`（单一集群完整持有）或 `CROSS_CLUSTER_ASSEMBLY`（跨集群拼合）。
4. 任务结论：
   - `CONTINUE`（可继续）：执行集群名义和故障后均持有完整可用副本且无致命冲突。
   - `REDISPATCH`（需重派）：执行集群不能独立完整覆盖，但当前进度未越界、无故障导致的不可用。
   - `PAUSE`（必须暂停）：批次数据缺陷、执行集群无副本、进度超过名义/故障后覆盖、任务节点掉线等。
5. 故障迁移：
   - 仅对存在故障影响路径的批次生成建议；健康批次不写入 `migration_recommendations`。
   - 若存在健康完整集群且批次最高进度不超过完整覆盖页数，输出 `ROLLBACK_COMPLETE_COPY` 和回滚目标集群。
   - 否则选择故障后最佳健康集群，输出 `MIGRATE_HEALTHY_CLUSTER`、目标集群和目标缺口页清单。
   - 没有任何健康候选时输出 `WAIT_FOR_RECOVERY`。

## 断点续跑与增量核验

`run` 为每个批次开启独立事务，写入该批次的归属、页级覆盖、页面映射、任务结论、故障影响、迁移建议和 `batch_commits` 提交记录后才提交。模拟中断可使用隐藏参数：

```bash
python3 archive_verify.py run ... --db archive_audit.db --crash-after 2
python3 archive_verify.py run ... --db archive_audit.db
```

第二次运行会找到同一输入指纹下的 `running` 验证运行，只处理 `batch_commits` 中未提交的批次；已提交批次不会重复写入，未提交批次不会跳过。

批次增删、副本补齐或节点恢复后，可只重算受影响区间并与全量结果比较：

```bash
python3 archive_verify.py incremental-check \
  --batches samples/batches.json \
  --replicas samples/replicas.json \
  --tasks samples/tasks.json \
  --events samples/events.json \
  --db archive_audit.db \
  --affected B-002,B-003 \
  --trigger-event-id EVT-20261206-NODE-W1-FAIL
```

也支持 `--range B-001:B-004`（按批次 ID 字典序）和重复的 `--trigger-event-id`。默认将增量结果按批次事务写入；`--no-apply` 只比对。报告中 `comparison.first_mismatch` 给出首个不一致项的批次、字段名、重算值和全量值。

批次删除时，可把已从清单移除但仍在 SQLite 中的批次 ID 传入 `--affected`；增量命令会按批次事务删除其当前归属、覆盖、任务和建议视图，并写入 `change_history.change_kind='batch_deleted'` 记录。普通 `run` 重跑当前清单时也会自动清理数据库中已不存在的批次当前视图，同时保留历史记录。

## SQLite 检查

数据库默认是当前目录下的 `archive_audit.db`，包含 `batches`、`page_map`、`page_coverage`、`task_findings`、`fault_impacts`、`migration_recommendations`、`change_history`、`history_triggers`、`batch_commits`、`runs` 和覆盖核对表，并提供 `v_batch_ownership`、`v_page_coverage`、`v_task_conflicts`、`v_migration_recommendations`、`v_batch_history` 视图。

可使用系统 `sqlite3` CLI；当前 Python 3.14 环境也可直接使用标准库提供的 `python3 -m sqlite3`：

```bash
python3 -m sqlite3 archive_audit.db "SELECT batch_id, owner_cluster_id, ownership_basis FROM v_batch_ownership ORDER BY batch_id;"
python3 -m sqlite3 archive_audit.db "SELECT batch_id, task_id, verdict, conflict_flags_json FROM v_task_conflicts ORDER BY batch_id, task_id;"
python3 -m sqlite3 archive_audit.db "SELECT batch_id, action, target_cluster_id, gap_pages_json FROM v_migration_recommendations;"
python3 -m sqlite3 archive_audit.db "SELECT batch_id, changed_at, change_kind, trigger_event_ids_json, changed_fields_json FROM change_history ORDER BY history_id;"
```

若系统安装了 `sqlite3` CLI，可把上述 `python3 -m sqlite3` 替换为 `sqlite3`：

```bash
sqlite3 archive_audit.db "SELECT batch_id, owner_cluster_id, ownership_basis FROM v_batch_ownership ORDER BY batch_id;"
sqlite3 archive_audit.db "SELECT batch_id, task_id, verdict, conflict_flags_json FROM v_task_conflicts ORDER BY batch_id, task_id;"
sqlite3 archive_audit.db "SELECT batch_id, action, target_cluster_id, gap_pages_json FROM v_migration_recommendations;"
sqlite3 archive_audit.db "SELECT batch_id, changed_at, change_kind, trigger_event_ids_json, changed_fields_json FROM change_history ORDER BY history_id;"
```

当前容器未安装 `sqlite3` 命令时，可用 Python 标准库检查同一数据库：

```bash
python3 - <<'PY'
import sqlite3
conn = sqlite3.connect("archive_audit.db")
for row in conn.execute("SELECT batch_id, owner_cluster_id, ownership_basis FROM v_batch_ownership ORDER BY batch_id"):
    print(row)
PY
```

## 样本场景

| 批次 | 验证点 | 预期 |
| --- | --- | --- |
| `B-001` | 完整集群与正确任务 | 归属 `C-EAST`，任务 `CONTINUE`，无建议 |
| `B-002` | 错误派往部分副本集群 + 节点掉线 | 归属 `C-EAST`，任务 `PAUSE`，回滚 `C-EAST` |
| `B-003` | 平局/覆盖排序、故障后迁移 | 归属 `C-WEST`，迁往 `C-SOUTH`，缺口 `[1,2,3]` |
| `B-004` | 同覆盖、同总量、字典序与并行任务 | 归属 `C-ALPHA`；`T-B004-01/02` 稳定排序并标冲突 |
| `B-005` | 声明 6 页但出现页号 7 | `data_defect=true`，任务必须暂停 |
| `B-006` | 健康完整批次 | 任务可继续，不出现在迁移建议中 |
