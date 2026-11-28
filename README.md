# 区域气象多副本观测修复组件

这是一个仅使用 Python 3 标准库与内置 `sqlite3` 的领域组件和确定性运行示例，用于处理跨区气象观测表的多副本版本历史、落后读修复、并发写入裁决、写回一致性核对，以及分区解除后的增量恢复。

组件以版本向量而不是单一计数器表示副本状态。版本关系严格依据各副本分量的逐位比较；并发裁决才使用观测时刻和副本优先级。所有版本历史、副本状态、读取会话、修复动作、冲突痕迹与一致性检查均持久化到 SQLite。

## 快速开始

```bash
# 首次运行并重建全部输出
python3 -m weather_repair run --reset

# 重复运行：读取同一 SQLite，输出相同终态，不重复计入写回
python3 -m weather_repair run

# 查看已持久化状态并刷新报告
python3 -m weather_repair status

# 运行验收测试
python3 -m unittest discover -s tests -v
```

也可直接执行：

```bash
python3 main.py --reset
python3 run_demo.py
```

默认文件：

- `weather_ops.db`：SQLite 持久化文件。
- `fixtures/`：固定种子生成的测站、副本、观测事件、副本日志和分区恢复事件。
- `reports/`：比对清单、修复明细、冲突痕迹和一致性报告。

以上路径都可通过 `--db`、`--fixtures`、`--reports` 覆盖。

## 确定性示例

默认种子为 `20261129`。示例生成 4 个测站、3 个副本、16 条正常观测记录，并刻意注入三类非法输入：

- 重复测站编号：`WV-DUPLICATE-STATION`。
- 父版本不存在：`WV-PARENT-NOT-FOUND`。
- 同副本分量相对父版本回退：`WV-COMPONENT-REGRESSION`。

正常记录覆盖：

- 两副本持有同一版本。
- 一个副本支配另一个副本。
- 两个副本形成严格并发分支。
- 故障副本 `R-C` 在 6 条受影响记录上保留旧版本或并行分支。

示例初始在线副本为 `R-A`、`R-B`。`R-C` 初始不可读；分区解除后只对 `ST-N01` 与 `ST-N03` 的指定时间窗恢复可读性，因此未受影响记录不会被重算或改写。

## CLI 与续算演示

```bash
# 每一轮最多提交一个修复动作，反复运行直到 phases 全部 complete
python3 -m weather_repair run --reset --max-action-writes 1
python3 -m weather_repair run --max-action-writes 1
python3 -m weather_repair run --max-action-writes 1
```

每次修复动作都在一个 `BEGIN IMMEDIATE` 事务内完成：

1. 更新目标副本站点记录内容与版本向量。
2. 追加副本日志尾。
3. 将 `repair_actions` 从 `planned` 改为 `applied` 并记录事务标识。

因此中断只会发生在整个动作提交前或提交后，不会出现“状态已改但动作未记账”或“动作已记账但状态未改”。续算从 `planned` 动作继续；已完成动作和写回不会再次计入。

`status` 只读取既有数据库，不执行修复。若数据库或 SQLite 结构不存在，会创建空结构；真正执行仍使用 `run`。

## 处理流程

1. **解析与校验**：读取 JSON 夹具，建立候选版本集，再按父链拓扑接纳。非法版本及其日志只进入 `rejected_versions`，不进入 `versions`、`version_edges` 或后续比对。
2. **版本 DAG**：按 `(station_id, observed_at)` 索引版本，父版本向量与父节点边同时持久化。若输入省略 `parent_version_id`，可从同一记录中唯一匹配父版本向量的已声明版本推断父链。
3. **逐对偏序**：对同一记录的所有合法写入版本逐对比较，输出 `dominates`、`dominated_by`、`concurrent` 或 `equal`，并给出两侧更大的副本分量及差值。
4. **读取诊断**：对每条记录聚合在线副本当前向量和日志尾。每个在线副本恰好属于 `lagging`、`latest` 或 `concurrent`；故障未恢复副本进入 `unreadable`，不会误判为落后。
5. **读修复**：对落后副本选择一个严格支配其当前版本的在线版本，按记录粒度回填内容和向量。每个动作保存触发读取会话 `session_id`、修复前后值、修复前后向量和支配关系证据。
6. **并发裁决**：对未被支配的并发前沿按“观测时刻较大者优先，同刻真实写入副本的优先级更高者优先”选择胜者；合并向量为全部并发分支逐分量最大值。被压制分支的原始值、写入副本、当前持有副本、父版本向量、旧向量与压制原因写入冲突痕迹。
7. **写回与核对**：合并结果写回该记录的全部在线副本。一致性检查逐记录、逐副本比较向量和要素字段，任何残留差异都会输出 `component_diffs` 与 `value_diffs`，不会用整表覆盖掩盖。
8. **分区恢复**：只把恢复事件时间窗内绑定的记录置为可读，只重做这些记录的版本偏序、诊断、读修复、冲突裁决和写回。恢复前状态与版本历史快照共同校验未受影响时段完全未变。
9. **增量对照**：使用恢复前快照重建全量计划的纯内存副本，逐记录比较增量与全量的状态签名、修复计划、冲突结论和终态。比较结果写入 `incremental_verifications`。

## 版本向量语义

版本向量是 `{replica_id: counter}` 的稀疏映射，零分量不存储。

- `A` 支配 `B`：对每个副本分量 `A[i] >= B[i]`，且至少一个分量严格更大。
- `A` 被 `B` 支配：反之。
- `A` 与 `B` 并发：同时存在 `A[i] > B[i]` 与 `A[j] < B[j]`。
- 观测时刻只用于冲突裁决胜者选择，不参与偏序判定。

输入版本自己的向量分量为 `seq`，写入副本分量在父版本基础上恰好推进 1；任何分量低于父版本都会被拒绝。

## 状态清单

`reports/read_diagnostics.json` 中每条记录包含：

- `online_replicas`：当前可读副本集合。
- `lagging`：被其他在线版本支配的副本。
- `concurrent`：至少与一个在线版本并发的副本。
- `latest`：既未被支配、也没有并发关系的副本。
- `unreadable`：故障未恢复、缺记录或状态不可读的副本。

`lagging`、`concurrent`、`latest` 三者两两互斥，并集等于 `online_replicas`。`unreadable` 与在线三分类不混用。

## SQLite 持久化

主要表：

- `versions`、`version_components`、`parent_components`、`version_edges`：版本历史与 DAG。
- `rejected_versions`：业务错误码及原始坏输入。
- `replica_log_entries`：各副本修改日志与日志尾。
- `replica_record_state`：按记录物化的副本内容、向量与可读性。
- `read_sessions`、`read_observations`：修复前/后同一读取会话的取值。
- `comparison_results`、`diagnostic_results`、`diagnostic_lists`：偏序清单与状态清单。
- `repair_actions`：读修复、合并写回和补充写回的动作账本。
- `conflict_traces`、`conflict_branches`：胜者、合并向量与被压制分支。
- `consistency_checks`：逐副本差异定位。
- `recovery_events`、`state_snapshots`、`incremental_verifications`：恢复范围、恢复前快照和增量/全量核验。
- `phases`：阶段状态、错误与结果数。

## 报告

`reports/` 主要文件：

- `comparisons.json`：逐记录逐对偏序与分量差量。
- `read_diagnostics.json`：初始落后、并发、最新、不可读清单。
- `read_repair.json`：逐条回填明细、修复后向量与触发读取会话。
- `conflict_resolution.json`：胜者、合并向量、被压制分支及父子向量。
- `writeback.json`：全部在线副本的合并写回动作。
- `consistency_before_recovery.json`、`consistency_final.json`：逐副本一致性核对。
- `read_value_comparison.json`：初始修复前后同一读取会话的要素值对比。
- `recovery_comparisons.json`、`recovery.json`、`recovery_read_repair.json`、`recovery_conflict_resolution.json`、`recovery_writeback.json`：分区恢复局部偏序、动作与冲突结论。
- `incremental_verification.json`、`unaffected_state_check.json`：增量/全量对照与未受影响时段状态、版本历史不变校验。
- `report.json`：聚合报告与阶段状态。

## 输入夹具格式

`fixtures/` 包含：

- `stations.json`：`station_id`、`name`、`region`。
- `replicas.json`：`replica_id`、`priority`、`region`、`initial_status`。
- `observations.json`：观测事件编号、测站、观测时刻、要素值、来源副本。
- `replica_logs.json`：副本日志序号、动作、内嵌版本；版本包含写入副本、修改序号、父版本、父版本向量、向量和要素值。
- `recovery_events.json`：测站、恢复时间窗、恢复副本。
- `manifest.json`：种子与输入摘要。

观测时刻使用可排序的 UTC ISO 字符串，例如 `2026-11-29T01:00:00Z`。

## 业务错误码

| 错误码 | 含义 |
|---|---|
| `WV-PARENT-NOT-FOUND` | 父版本不存在或父版本自身被拒绝 |
| `WV-COMPONENT-REGRESSION` | 版本向量相对父版本出现分量回退 |
| `WV-DUPLICATE-STATION` | 测站编号重复 |
| `WV-DUPLICATE-VERSION` | 同一版本标识存在互相矛盾的日志定义 |
| `WV-PARENT-VECTOR-MISMATCH` | 声明父版本向量与父节点实际向量不一致 |
| `WV-DUPLICATE-OBSERVATION` | 观测事件或记录键重复 |
| `WV-SEQUENCE-MISMATCH` | 修改序号与写入副本分量不一致 |
| `WV-UNKNOWN-STATION` | 引用未知测站 |
| `WV-UNKNOWN-REPLICA` | 引用未知副本 |
| `WV-UNKNOWN-OBSERVATION` | 版本没有对应观测事件 |
| `WV-VERSION-CYCLE` | 父链形成环 |
| `WV-MALFORMED-VERSION` | 输入字段格式非法 |

## 测试覆盖

`tests/test_weather_repair.py` 覆盖：

- 严格逐分量支配、被支配、并发、相等，以及观测时刻不参与偏序。
- 冲突裁决的观测时刻优先与副本优先级次之规则。
- 三类坏输入拒绝及非法版本不进入 DAG/比对。
- 状态清单互斥与在线副本全覆盖。
- 读修复会话、冲突痕迹、全副本合并写回和最终一致性。
- 分区恢复只重做受影响记录，增量与全量逐记录一致。
- 重复运行不重复计数。
- `--max-action-writes 1` 逐动作中断后与不中断运行到达相同终态。
