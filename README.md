# 校园实验会话物化视图运维原型

本工作区实现一套仅依赖 Python 3 标准库与 SQLite 的离线原型，用于：

- 从三类物化视图 SQL 定义中解析分组键、聚合表达式和过滤谓词；
- 判断教师检索是否能被视图直接回答、需要按查询范围补齐分组，或完全无法覆盖；
- 根据脏分组、新鲜度容忍窗口和刷新代价权重选择直接命中、增量刷新或退回基表；
- 按批次推导受影响分组，只重算相关分组，并记录新旧值及来源会话；
- 以基表全量重算为独立基准逐视图逐组核对增量结果；
- 处理结束时刻缺失、状态回退、批内重复、迟到更新和乱序写入；
- 将裁决、刷新账目和差异清单持久化，支持进程中断后续跑同一批次。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-611

# 一条命令生成固定种子样本并完成全部演示
python3 lab_ops.py demo --reset

# 等价的显式步骤
python3 lab_ops.py generate --sample-dir samples --seed 20261130 --reset
python3 lab_ops.py run \
  --sample-dir samples \
  --db runtime/lab_ops.sqlite3 \
  --report runtime/lab_ops_report.json \
  --reset

# 只输出紧凑结论
python3 lab_ops.py run \
  --sample-dir samples \
  --db runtime/lab_ops.sqlite3 \
  --report runtime/lab_ops_report.json \
  --summary

# 单独运行人工边界样本
python3 lab_ops.py check-boundaries \
  --sample-dir samples \
  --db runtime/lab_ops.sqlite3
```

默认输出完整 JSON 报告；`--summary` 只保留覆盖结论、路由裁决、核对结果和刷新汇总。报告同时写入 `--report` 指定路径，裁决、账目和差异也保存在 SQLite 中。

## 生成文件

`generate` 会在样本目录写入：

| 文件 | 内容 |
| --- | --- |
| `manifest.json` | 固定种子、格式版本和样本内容指纹 |
| `sessions.json` | 初始实验会话 |
| `updates.json` | 按逻辑时刻排列的更新批次 |
| `queries.json` | 教师检索及逻辑时刻 |
| `views.json` | 三类物化视图 SQL、新鲜度窗口、代价权重和预算 |
| `views.sql` | 可直接阅读的视图定义 |
| `boundary_cases.json` | 人工构造的分组变更、去重和乱序边界 |
| `courses.json` / `labs.json` | 课程维表与实验台维表 |

相同种子和相同代码生成的文件逐字节一致。样本指纹参与运行 ID，换样本后必须使用新的数据库或 `--reset`。

运行后本地文件包括：

- `runtime/lab_ops.sqlite3`：基表、物化表、刷新账目、检索裁决、核对结果和运行状态；
- `runtime/lab_ops_report.json`：完整可读报告。

## 数据与视图

基表 `lab_sessions` 的主键是 `session_id`。每条记录包含课程、实验台、实验类型、开始/结束时刻、运行状态、耗材用量、成绩标记、逻辑事件时刻和最后应用批次。

课程维表 `dim_course` 控制课程是否启用；实验台维表 `dim_lab` 提供房间、实验台类型和近邻组 `neighbor_group`。

三类物化视图均在运行时由 SQL 解析得到：

1. `mv_course_type`
   - 分组键：`course_id, experiment_type`
   - 过滤：课程启用、结束时刻非空、状态为 `completed` 或 `aborted`
2. `mv_time_slot`
   - 分组键：小时时段 `time_bucket, course_id, experiment_type`
   - 过滤：课程启用、结束时刻非空、状态为 `completed`
3. `mv_lab_neighbor`
   - 分组键：`lab_neighbor, lab_id, status`
   - 过滤：课程与实验台启用、结束时刻非空

每张物化表均保存 `session_count`、`consumable_sum`、`consumable_avg`，并额外记录 `refreshed_at`、`refresh_batch_id` 和 `source_row_count`。聚合表达式与 WHERE 谓词不是外部硬编码到路由层，而是由 `lab_ops/sqlview.py` 从 `views.json` 的 SQL 中解析。

## 覆盖结论

每条检索会对每个视图输出以下三种结论之一：

- `DIRECT_HIT`：查询分组键与视图分组键完全一致，且指标和过滤条件均可由该视图表达。
- `NEEDS_GROUP_RANGE`：查询是视图分组键的子集，可在视图现有分组上继续汇总；也可能需要补齐查询所圈定的分组子集。
- `UNCOVERABLE`：缺少分组键、缺少指标，或过滤/时段条件没有被该视图物化。

覆盖原因码包括：

- `COVER_EXACT_GROUP`
- `COVER_ROLLUP_GROUP`
- `COVER_FILTER_MATERIALIZED`
- `COVER_FILTER_IMPLIED`
- `UNCOVERABLE_MISSING_GROUP_KEY`
- `UNCOVERABLE_MISSING_METRIC`
- `UNCOVERABLE_UNMATERIALIZED_FILTER`
- `UNCOVERABLE_UNMATERIALIZED_TIME_RANGE`

例如，查询 `course_id` 单键汇总可由 `mv_course_type` 继续汇总回答，因此是 `NEEDS_GROUP_RANGE`；查询同时要求 `course_id, lab_id, status` 时，没有任何单一视图同时具备这些分组键，结果是 `UNCOVERABLE`。

## 刷新裁决

每次命中视图时，只检查“视图过滤条件已经圈定、且与本次查询分组范围相交”的脏分组：

```text
estimated_cost = dirty_groups_in_query_scope × view.cost_weight
```

判断顺序：

1. 没有脏分组：`USE_DIRECT` / `VIEW_FRESH`。
2. 有脏分组但均未超过 `freshness_tolerance_sec`：`USE_DIRECT` / `DIRTY_WITHIN_FRESHNESS_WINDOW`。
3. 超过新鲜度窗口且 `estimated_cost <= refresh_budget`：`REFRESH` / `REFRESH_COST_WITHIN_BUDGET`。
4. 超过窗口且代价超出预算：`FALLBACK` / `REFRESH_COST_OVER_BUDGET`。

最终检索模式：

- `VIEW_DIRECT`：直接使用视图，理由为 `VIEW_DIRECT_FRESH` 或 `VIEW_DIRECT_WITHIN_FRESHNESS_WINDOW`；
- `VIEW_AFTER_REFRESH`：先刷新查询范围内的脏分组，再使用视图；
- `BASE_FALLBACK`：代价超预算时退回基表；若所有视图均无法覆盖，理由为 `BASE_FALLBACK_NO_COVERING_VIEW`。

代价只按本次查询相交的脏分组计算，不会把同一视图内无关分组的刷新成本计入。

## 批次、去重与增量刷新

批次按 `logical_ts` 排序，批次内操作按 `op_seq` 排序。

- 同一批次同一会话出现多次写入时，`op_seq` 最大的记录生效，较早记录标记为 `DUPLICATE_IN_BATCH`；
- 业务字段完全相同但再次到达的记录标记为 `IDENTICAL_REPLAY`，不产生受影响分组；
- 事件时刻早于当前版本、且业务字段不同的记录标记为 `STALE_OUT_OF_ORDER`，不覆盖新版本。

只有真正改变基表当前版本的会话才参与受影响分组推导。对每个视图，分别计算旧记录和新记录是否满足视图过滤条件及所属分组，然后取并集：

- 更换课程、实验类型、时段或实验台时，新旧分组都会进入脏集合；
- 状态回退或结束时刻变为空时，旧分组被删除，新版本不再进入该视图；
- 仅耗材变化且分组不变时，仍会把该分组标记为受影响；
- 被去重或乱序丢弃的写入不会产生多余受影响分组。

刷新时逐组从基表重算，仅对受影响分组执行 `INSERT/UPDATE/DELETE`。无关分组的 `refreshed_at` 不会改变。

## 全量基准与双路径核对

每个批次结束前，查询会先看到当前批次的脏状态，从而触发直接命中、刷新或回退裁决；随后该批次剩余脏分组自动刷新。

最终核对直接执行视图原始 SQL 对基表全量重算，不读取增量路径的中间状态。逐视图按分组键排序比较：

- 缺失分组：`MISSING_GROUP`，并标记缺失在 `VIEW` 还是 `BASE`；
- 数值不符：`VALUE_MISMATCH`，同时输出字段、两侧数值和 `base_minus_view`；
- 首个不一致分组与全部差异均写入 SQLite 和报告。

退回基表的检索会：

1. 用所选视图的 WHERE 语义在基表上按查询分组重算；
2. 在内存影子视图中仅重算查询范围内的脏分组，模拟“如果刷新该范围”的视图结果；
3. 将两路结果按键排序逐记录比对。

因此 `BASE_FALLBACK_COST_OVER_BUDGET` 也会输出可用且一致的比对结果。完全没有覆盖视图的检索只走规范基表语义，此时报告明确标记 `comparison.available = false`。

## 断点续跑

数据库记录每个批次的状态：

- `APPLIED`：基表更新和脏分组推导已提交，查询或自动刷新可能尚未完成；
- `COMPLETE`：该批次查询和刷新已经提交。

可主动模拟中断：

```bash
python3 lab_ops.py run \
  --sample-dir samples \
  --db runtime/resume.sqlite3 \
  --report runtime/resume-report.json \
  --reset \
  --stop-after-batch B02

# 去掉 --stop-after-batch 后重跑，同一数据库会从 B02 的已落库状态继续
python3 lab_ops.py run \
  --sample-dir samples \
  --db runtime/resume.sqlite3 \
  --report runtime/resume-report.json
```

批次应用、查询刷新和自动刷新分别使用 SQLite 事务。已完成批次、已写入的查询裁决和去重日志不会重复应用。重复运行已完成数据库只会重新执行独立核对，不改变批次结果。

## 边界样本

`boundary_cases.json` 手工列出期望的受影响分组和来源会话，覆盖：

- 课程、实验类型、小时时段和实验台近邻组同时迁移；
- 状态回退到 `not_started` 并从所有视图移除；
- 最初不满足过滤条件、更新后进入视图；
- 批内重复写入按最后 `op_seq` 生效；
- 乱序旧版本被丢弃；
- 完全相同的重放；
- 结束时刻缺失使记录持续不进入视图；
- 仅实验台变化导致课程/类型/时段分组不变但实验台分组迁移；
- 同一分组内仅耗材变化。

核查结果逐视图给出 `missing_groups`、`extra_groups` 和来源会话偏差。当前样本结果应为零遗漏、零多余。

## 代码与测试

```text
lab_ops.py                 CLI 入口
lab_ops/sqlview.py         视图 SQL 解析与谓词提取
lab_ops/samples.py         固定种子样本和人工边界样本
lab_ops/engine.py          SQLite、批次、路由、刷新、核对与续跑
lab_ops/cli.py             命令行
tests/test_lab_ops.py      标准库 unittest
```

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖视图解析、确定性生成、三种覆盖结论、三种最终路由模式、回退双路径一致、全量基准一致、边界分组无遗漏/无多余，以及暂停后续跑不重复写账。
