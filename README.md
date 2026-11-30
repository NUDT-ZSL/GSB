# 冷链交接保存点事务管理器

这是一个只依赖 Python 3 标准库和 SQLite 的本地事务管理内核。它把冷链交接复合事务切成嵌套保存点，用 SQLite 原生保存点撤销数据，同时为 SQLite 不暴露的逻辑锁和游标建立独立检查点。

样例覆盖交接单头、温控采样、箱体探头关联和签收台账。温控采样在较外层保存点中确认；后续探头冲突、签收校验失败只会回滚当前段，已经确认的采样、行版本和 `AUTOINCREMENT` 序号保持不变。

## 快速运行

要求 Python 3.10+，不安装第三方包。

```bash
python3 -m unittest discover -v

python3 -m txmanager run \
  --case samples/cold_chain_case.json \
  --outdir build/demo

python3 -m txmanager replay \
  --record build/demo/run_record.json \
  --outdir build/replay

python3 -m txmanager inspect --record build/demo/run_record.json
```

`run` 生成：

- `build/demo/transaction.db`：实际执行后的 SQLite 数据库。
- `build/demo/run_record.json`：可独立重放的完整持久化记录。
- `build/demo/run_report.json`：逐保存点数据差异、锁、游标、失败恢复和最终结论。
- `build/demo/verification.json`：独立参考执行、全事务回滚和记录重放的一致性结果。

主样例最终结论为 `COMMIT`，参考执行、全事务回滚对照、日志重放和嵌入用例重跑均为 `PASS`。

## 主样例结果

- 两次注入失败都按最近可用保存点做部分回滚，事务最终提交。
- `sp_samples` 中两笔已确认温控采样保留，`temperature_sample` 自增序列最终为 `3`。
- `sp_links` 失败释放 `probe_link` 行锁；等待会话随后获准该锁，不阻塞事务推进。
- `sp_signoff` 失败撤销已插入的签收行，并关闭检查点之后新开的游标。
- `cur_samples` 从位置 `2` 恢复到检查点位置 `1`，下一次读取没有跳过行。
- 最终交接单头版本为 `4`，签收重试成功，箱体关联和签收数据一致。

## 事务脚本

脚本是 JSON。`steps` 中每条语句都有稳定 `id`，保存点名在同一活动栈内必须唯一，释放后可以再次使用。

```json
{
  "case_id": "cold-chain-handover-001",
  "transaction_id": "TX-COLD-20261201-001",
  "schema_file": "schema.sql",
  "seed_file": "seed.sql",
  "steps": [
    {"id": "S1", "op": "savepoint", "name": "sp_head"},
    {
      "id": "S2",
      "op": "insert",
      "table": "handover_head",
      "values": {
        "handover_id": "H-1",
        "batch_no": "B-1",
        "status": "RECEIVING",
        "row_version": 1,
        "updated_step": "S2"
      }
    },
    {
      "id": "S3",
      "op": "update",
      "table": "handover_head",
      "where": {"handover_id": "H-1"},
      "set": {"status": "SAMPLED"},
      "increment": {"row_version": 1}
    },
    {"id": "S4", "op": "release", "name": "sp_head"},
    {"id": "S5", "op": "commit"}
  ]
}
```

支持的操作：

| 操作 | 说明 |
| --- | --- |
| `savepoint` / `release` / `rollback_to` | 保存点栈操作，字段为 `name` |
| `insert` | `table`、`values`，可选 `or` |
| `update` | `table`、`where`、`set`、`increment`；无条件更新需 `allow_all` |
| `delete` | `table`、`where`；无条件删除需 `allow_all` |
| `sql` | 单条原生 SQL；也识别原生 `SAVEPOINT`、`RELEASE`、`ROLLBACK TO` |
| `acquire_lock` / `release_lock` | `scope`、`table`、`key`、`mode` |
| `open_cursor` / `fetch` / `seek_cursor` / `refresh_cursor` / `close_cursor` | 逻辑游标操作 |
| `validate` | 执行查询并与 `expect`/`equals` 比较 |
| `inject_failure` | 主动产生可恢复失败 |
| `commit` / `rollback` | 显式结束事务 |

`schema_file`/`seed_file` 相对于用例 JSON 所在目录。也可以直接写 `schema_sql`/`seed_sql`。

### 失败注入

```json
"failure_injections": [
  {
    "id": "FAIL-1",
    "step_id": "S14",
    "timing": "before",
    "error_code": "PROBE_NUMBER_CONFLICT",
    "message": "probe conflict",
    "recover": true
  }
]
```

`timing` 为 `before` 时不执行失败语句；为 `after` 时先执行再撤销其效果。可恢复失败自动回滚到当前最内层保存点，并继续执行后续语句。没有活动保存点时整笔事务回滚。SQLite 唯一约束、校验、锁冲突等运行期错误走相同恢复路径。

## 锁规则

锁资源是 `table:<table>` 或 `row:<table>:<canonical-key>`，模式为 `S`/`X`。固定兼容规则：

- 同一行或同一表上 `S` 与 `S` 兼容。
- 同一行或同一表上任意 `X` 与其他锁冲突。
- 表级 `S` 与同表行级 `S` 兼容，与同表行级 `X` 冲突。
- 表级 `X` 与同表所有行锁、表锁冲突。
- 不同表或不同行互相兼容。

并发动作通过顶层 `concurrent_actions` 在指定 `after_step` 请求锁。被拒绝的会话立即得到 `granted: false`，不阻塞事务。保存点回滚恢复事务锁集合后，被拒绝请求按输入顺序重试；若锁已释放则记录 `RETRY_GRANT`。

## 游标检查点

每个游标记录所属 SQL、位置、完整结果行、主键和 `visible_snapshot`。保存点创建时同时保存所有游标状态：

- 检查点前已打开的游标恢复到保存点位置和可见快照。
- 检查点后新开的游标在回滚时关闭，不能继续指向已撤销行。
- 每次 `OPEN`、`FETCH`、`SEEK`、`RESTORE`、`CLOSE` 都进入游标事件流。

## 业务错误码

| 错误码 | 触发条件 |
| --- | --- |
| `SAVEPOINT_DUPLICATE` | 创建当前活动栈中已存在的保存点名 |
| `SAVEPOINT_NOT_FOUND` | 释放不存在或已释放的保存点 |
| `SAVEPOINT_RELEASED` | 回滚到已释放保存点 |
| `LOCK_CONFLICT` | 事务锁请求被其他会话拒绝 |
| `LOCK_NOT_HELD` | 释放事务未持有的锁 |
| `CURSOR_NOT_FOUND` | 使用不存在或已关闭游标 |
| `VALIDATION_FAILED` | `validate` 期望值不匹配 |
| `CHECKPOINT_MISMATCH` | 回滚后快照与保存点检查点不一致 |
| `SQLITE_ERROR` | SQLite 运行期约束或执行错误 |

保存点业务错误是致命脚本错误，会安全回滚整笔事务，`outcome.business_code` 保留确定性错误码。

## 输出内容

`run_report.json` 主要字段：

- `initial_snapshot` / `final_snapshot`：完整初态与终态。
- `data_snapshot_diff`：表、主键、列粒度的净插入/更新/删除条目及来源保存点。
- `sequence_diff`：自增序号前后值。
- `continuity_checks`：每次回滚的检查点摘要、主键集合、行版本、自增序列核对。
- `savepoint_trace`：`CREATE`、`RELEASE`、`ROLLBACK_TO`、`COMMIT`/`ROLLBACK` 栈轨迹。
- `savepoint_summaries`：各保存点创建快照摘要、锁/游标集合、回滚差异和段内差异。
- `failure_recovery`：失败语句、回滚目标、撤销条目数、释放锁和游标变化。
- `statement_log`：逐语句执行状态、前后快照摘要、数据/锁/游标事件。
- `locks`：每一步锁持有、拒绝、释放、恢复及并发会话裁决。
- `cursors`：游标事件、检查点位置和最终状态。
- `verification`：所有交叉校验结果。

`run_record.json` 额外保存完整案例、初始/终态快照、全部保存点检查点快照和列级变更日志，因此不依赖原始输入文件即可重放。

## 验收层次

`run` 默认执行四类独立核对：

1. 列级变更日志从初态重放到终态，摘要和全表内容完全一致。
2. 持久化记录中的嵌入用例重新执行，终态、保存点轨迹、语句日志、故障、锁和游标状态一致。
3. 独立原生 SQLite 参考执行器重跑脚本，终态和每个保存点摘要一致。
4. 强制整笔事务回滚的参考执行回到初始快照，证明没有跨事务泄漏。

`replay` 还会从记录材料化新的 SQLite 数据库，并核对它的快照摘要与记录终态一致。

## 目录

```text
txmanager/          事务内核、锁、游标、快照、参考执行、重放、CLI
samples/            确定性冷链输入、表定义、种子数据
tests/              标准库 unittest 验收
```

外部会话锁通过同一本地进程内的确定性仲裁器模拟；数据事务、保存点和自增序列由真实 SQLite 文件事务执行。该实现不连接网络数据库，也不安装第三方依赖。
