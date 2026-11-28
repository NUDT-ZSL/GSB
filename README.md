# 场馆票务事务执行内核

一个只依赖 Python 3 标准库的确定性本地执行内核，用于复算场馆票务平台的订单、票券、入场记录、退票申请与座位状态变更。

核心能力：

- 解析表定义和外键声明，支持 `CASCADE`、`SET NULL`、`RESTRICT`、`NO ACTION`，以及 `IMMEDIATE` / `DEFERRED` 检查时机。
- 构建引用依赖图，使用强连通分量和拓扑排序输出删除安全顺序；对自引用和互相引用给出处理说明。
- 每个事件独立开启 SQLite 事务，逐条输出变更、受影响行、首个冲突、提交检查和最终状态。
- 订单关闭按照业务级联声明依次关闭退票申请、作废票券、释放座位，并记录每一步的来源和前/后值。
- 入场核验为只读路径，不写订单、票券或已有入场记录；历史入场记录通过独立 `entry_record` 事件写入。
- 延迟外键允许事务内短暂悬空，提交时统一校验；失败则整笔回滚，并输出外键、悬空值和提交检查结果。
- 快照带逐行 `_version` 和内容/版本哈希，可区分相邻快照；最终校验座位、票券、退票、订单的一致性。
- 按订单和场次汇总核验/退票结果，并提供可由逐事件记录复算的校验项目。

## 快速开始

环境：Linux / WSL Ubuntu，Python 3.10+，无第三方包。

```bash
cd /home/liang/feedback/uid42a8691e-default-529

# 1. 按固定种子生成确定性的表、外键、级联规则和事件流
python3 -m ticket_kernel.cli generate --out-dir samples --seed 20261129

# 2. 执行事件流，结果同时写入文件并输出到 stdout
python3 -m ticket_kernel.cli run \
  --schema samples/schema.json \
  --events samples/events.json \
  --cascades samples/cascades.json \
  --output out/ticket_run.json

# 3. 运行验收测试
python3 -m unittest discover -v
```

也可以使用独立表定义和外键文件：

```bash
python3 -m ticket_kernel.cli run \
  --tables samples/tables.json \
  --foreign-keys samples/foreign_keys.json \
  --events samples/events.json \
  --cascades samples/cascades.json \
  --output out/ticket_run.json
```

`--snapshots` 可选 `key`（默认，关键事件）、`all`（每个事件）或 `none`。

固定种子样本包含 36 个事件：

- 31 个普通提交事件。
- 3 个事务回滚：延迟悬空引用提交失败、`RESTRICT` 立即拒绝、`NO ACTION` 延迟提交拒绝。
- 2 次只读入场核验拒绝，它们不产生回滚或数据写入，事务仍以只读 `COMMITTED` 结束。
- 24 个关键事件快照。

最终 `final_state.consistent` 和 `recompute.ok` 均为 `true`。

## 项目结构

```text
ticket_kernel/
  schema.py       表/外键解析、强连通分量、依赖图与拓扑序
  cascades.py     业务级联声明、步骤依赖排序、模板选择器
  database.py     SQLite 行存储、行版本、快照、延迟外键安全网
  engine.py       事件事务、级联展开、约束检查、汇总与复算
  generator.py    固定种子模式和事件流生成器
  cli.py          generate / run 命令行入口
tests/
  test_kernel.py  端到端与约束语义测试
samples/          固定种子生成物
out/              实际执行审计报告
```

## 输入契约

### 表定义

`schema.json` 同时包含 `tables` 和 `foreign_keys`。也可拆分成 `tables.json` 与 `foreign_keys.json`。

```json
{
  "tables": [
    {
      "name": "ticket",
      "columns": [
        {"name": "id", "type": "TEXT", "primary_key": true},
        {"name": "order_id", "type": "TEXT", "not_null": true},
        {"name": "status", "type": "TEXT", "not_null": true}
      ]
    }
  ],
  "foreign_keys": [
    {
      "id": "fk_ticket_order",
      "from_table": "ticket",
      "from_columns": ["order_id"],
      "to_table": "order",
      "to_columns": ["id"],
      "on_delete": "CASCADE",
      "on_update": "CASCADE",
      "deferrable": true,
      "initially_deferred": true,
      "timing": "DEFERRED"
    }
  ]
}
```

约束：

- 每个表必须有主键，支持复合主键。
- 被引用列必须等于目标表的完整主键。
- 外键动作不区分大小写，`SET_NULL`、`NO_ACTION` 等写法会被规范化。
- `RESTRICT` 按 SQL 标准始终立即检查；即使声明延迟也会在报告警告中说明并强制立即。
- `NO ACTION` 遵循声明的检查时机。

### 业务级联

```json
{
  "rules": [
    {
      "id": "order.close",
      "event": "order_close",
      "root_table": "order",
      "steps": [
        {
          "id": "close_refunds",
          "target": "refund_application",
          "operation": "update",
          "match": {"order_id": "$order.id", "status": "OPEN"},
          "set": {"status": "CLOSED", "closed_at": "$event.occurred_at"}
        },
        {
          "id": "void_tickets",
          "target": "ticket",
          "operation": "update",
          "match": {"order_id": "$order.id"},
          "set": {"status": "VOID"},
          "depends_on": ["close_refunds"]
        }
      ]
    }
  ]
}
```

步骤按 `depends_on` 做稳定拓扑排序。事务级去重键为：

```text
(rule_id, step_id, table, primary_key)
```

同一个事务内再次触达同一级联行时，只记录 `deduplicated`，不会重复写入。

### 事件流

```json
{
  "version": 1,
  "seed": 20261129,
  "events": [
    {
      "id": "E013",
      "type": "refund_request",
      "snapshot": true,
      "data": {
        "id": "R1",
        "order_id": "O1",
        "ticket_id": "T1",
        "reason": "行程变更",
        "requested_at": "2026-11-29T10:05:00+08:00"
      }
    }
  ]
}
```

支持的事件类型：

| 类型 | 作用 |
| --- | --- |
| `insert` | 通用单行插入，用于场馆、场次、座位等准备数据 |
| `update` | 通用更新；若更新被引用主键，会展开 `ON UPDATE` 动作 |
| `delete` | 通用删除；按外键图展开 `ON DELETE` 动作 |
| `order_create` | 创建订单、票券并占用座位 |
| `order_pay` | 支付订单，票券转 `ACTIVE`，座位转 `SOLD` |
| `refund_request` | 创建退票申请，票券和座位转 `REFUND_PENDING` |
| `order_close` | 关闭订单并执行业务级联 |
| `entry_record` | 追加历史入场记录，不修改订单 |
| `checkin` | 只读入场核验，不写入任何表 |

`checkin` 与 `entry_record` 分离是为了严格满足“核验前后入场记录逐行不变”：

- `entry_record` 是写入历史记录的操作。
- `checkin` 只检查票券、订单、既有入场记录和座位状态；输出前后两份入场记录与订单行以及哈希。

## 输出契约

顶层报告主要字段：

| 字段 | 说明 |
| --- | --- |
| `schema.dependency_graph` | 边方向、边列表、拓扑序、反向拓扑序、自引用、循环组及处理说明 |
| `cascade_plan` | 业务级联规则、步骤顺序、拓扑排名和去重键 |
| `events` | 逐事件事务审计 |
| `snapshots` | 关键事件后的版本化行集合快照 |
| `rejections` | 全部拒绝（含只读核验拒绝） |
| `rollbacks` | 真正回滚的事务及首个冲突 |
| `verification_records` | 入场核验明细 |
| `summaries.by_order` | 按订单汇总 |
| `summaries.by_session` | 按场次汇总 |
| `recompute` | 汇总复算检查 |
| `final_state` | 最终外键、SQLite 安全网、一致性和表哈希 |

逐事件关键字段：

- `changes`：实际提交的逐行变更；包含 `before`、`after`、`row_version` 和 `origin`。
- `attempted_changes`：回滚前曾暂存、但最终未提交的变更。
- `cascade_changes`：业务级联或外键级联产生的已提交变更。
- `commit_check`：提交时延迟外键检查、SQLite 安全检查、不变量检查及结果。
- `first_conflict`：触发回滚或立即拒绝的首个冲突。
- `snapshot_id`：该事件对应的快照。

`origin` 区分：

- `event`：事件自身写入。
- `business_cascade`：`cascades.json` 声明的业务级联。
- `fk_cascade`：由外键 `CASCADE` 或 `SET NULL` 触发的写入。

## 约束与顺序语义

### 依赖图

边方向为：

```text
引用方（子表） -> 被引用方（父表）
```

因此：

- `topological_order` 是删除安全顺序，引用行先于被保护父行出现。
- `reverse_topological_order` 是插入安全顺序，父行先于子行出现。
- 自引用和互相引用先做强连通分量收缩，再对分量拓扑排序。
- 循环分量内部按表声明顺序稳定执行；事务级 visited/guard 集合防止递归重复。

### 删除与更新

- `CASCADE`：递归删除子行，或将子外键更新为新父键。
- `SET NULL`：将子外键列置空。
- `RESTRICT`：写入前立即预检并拒绝，`protected_records` 列出保护行。
- `NO ACTION` 立即：与 `RESTRICT` 一样立即拒绝。
- `NO ACTION` 延迟：允许父行操作，提交时校验并拒绝悬空引用。

立即保护采用“预检优先”：在展开任何 `CASCADE`/`SET NULL` 前先检查所有立即保护约束，因此立即拒绝事件不会留下前置级联写入。

### 延迟外键

每个事件都是一个 SQLite 事务：

1. `BEGIN IMMEDIATE`
2. 执行事件和级联写入
3. 每步检查立即外键
4. 提交前检查全部延迟外键
5. 检查业务一致性不变量和 SQLite `foreign_key_check`
6. `COMMIT`，或任一失败时 `ROLLBACK` 并恢复行版本

SQLite 内部外键声明统一使用“延迟 NO ACTION”作为安全网，实际四类动作由内核显式展开，避免 SQLite 与内核重复级联。

## 一致性不变量

每个事务提交前及最终状态都会检查：

- 座位 `RELEASED` 时，不得仍存在 `HELD`、`ACTIVE` 或 `REFUND_PENDING` 票券。
- `ACTIVE` 票券必须属于 `PAID` 订单；存在座位时座位必须为 `SOLD`。
- `HELD` 票券必须属于 `CREATED` 订单。
- `REFUND_PENDING` 票券必须存在 `OPEN` 退票申请。
- `OPEN` 退票申请对应的票券必须为 `REFUND_PENDING`。
- 已关闭退票申请的票券必须为 `VOID`。
- 已关闭订单的所有票券必须为 `VOID`，无 `OPEN` 退票，关联座位全部 `RELEASED`。

一旦失败，事务整体回滚，错误位置、首个冲突和不变量详情写入 `commit_check` 与 `first_conflict`。

## 复算方式

审计报告提供以下层级，可逐层复算：

1. **事件变更层**：`events[].changes` 和 `attempted_changes`。
2. **级联层**：`events[].cascade_changes`，每步含源操作、目标表、主键、前后值。
3. **快照层**：`snapshots[].tables.*.rows` 带 `_version`，包括内容哈希和版本哈希。
4. **汇总层**：`summaries.by_order`、`summaries.by_session`。
5. **复算检查**：`recompute.checks` 会把全部已提交 `changes` 独立重放成终态，
   与 SQLite 行集合逐表比对，并核对订单/场次核验次数、退票、作废票券和释放座位计数。

固定种子、相同输入和相同快照策略下，报告中的事务顺序、变更、行版本、快照哈希和汇总完全确定。

## 测试

```bash
python3 -m unittest discover -v
```

当前测试覆盖：

- 依赖图、删除安全拓扑、自引用和互相引用环。
- 四种外键动作和两种检查时机。
- 订单关闭级联顺序与同事务去重。
- 只读入场核验的行级不变性。
- 延迟悬空引用提交失败和状态恢复。
- `RESTRICT` 立即拒绝及保护记录。
- `NO ACTION` 提交时拒绝。
- `SET NULL` / `CASCADE` 实际执行。
- 快照行版本递增。
- 汇总复算、最终一致性和 CLI 文件/stdout 一致性。
