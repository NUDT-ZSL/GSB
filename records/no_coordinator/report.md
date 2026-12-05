# 故障转移推演报告 · no_coordinator

- 观测站：碳通量观测站-无协调者复核样本
- 固定种子：`20261206`；逻辑 horizon：60；租约时长/宽限：20/4 ticks
- 事件数：135；逻辑时刻数：41；同步段数：2
- 参考状态机逐事件核对：**match**（分歧数 0）

## 1. 选举与协调者变更

### E1 @逻辑时刻 12（事件序号 31）

- 触发原因：`heartbeat_loss`；协调者 N1 连续 3 次心跳丢失达到阈值 3（事件 seq=31）
- 原协调者：`N1`；参与竞选集合：`（无）`
- **结果：无协调者**。原因：没有节点满足最低健康门槛 min_health=80 且租约有效/已注册/未故障；排除明细：N1[outgoing_coordinator,node_faulted,health_below_min_health_80]；N2[health_below_min_health_80]；N3[health_below_min_health_80]

排除明细：
| 节点 | 排除原因 |
| --- | --- |
| N1 | outgoing_coordinator; node_faulted; health_below_min_health_80 |
| N2 | health_below_min_health_80 |
| N3 | health_below_min_health_80 |

## 2. 任务迁移表（按分片依赖先行排序）

（无迁移记录）

## 3. 故障转移窗口与同步连续性

| 选举 | 触发时刻 | 事件序 | 触发类型 | 原节点 | 新节点 | 窗口起 | 窗口止 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 12 | 31 | heartbeat_loss | N1 |  | 6 | 12 | 无协调者 |

- 丢失窗口：**2** 段，共 56 个到达点；受影响分片：`S1_RAW, S2_FLUX`
- 重复同步段：**0** 段，共 0 个序号点；受影响分片：`无`

### 丢失窗口明细

| 编号 | 分片 | 序号区间 | 起始时刻 | 结束时刻 | 点数 | 关联选举 |
| --- | --- | --- | --- | --- | --- | --- |
| L1 | S1_RAW | 3..30 | 6 | 60 | 28 |  |
| L2 | S2_FLUX | 3..30 | 6 | 60 | 28 |  |

## 4. 节点角色变化轨迹（摘要）

| 时刻 | 事件序 | 节点 | 角色变化 | 节点状态 | 原因/依据 |
| --- | --- | --- | --- | --- | --- |
| 0 | 1 | N1 | unregistered→coordinator | healthy | initial_coordinator_from_inventory |
| 0 | 2 | N2 | unregistered→standby | healthy | node_registered |
| 0 | 3 | N3 | unregistered→standby | healthy | node_registered |
| 6 | 15 | N1 | coordinator→offline | faulted | node_fault:原协调者故障 |
| 30 | 69 | N1 | offline→standby | healthy | node_recovered:N1 恢复 |
| 30 | 70 | N1 | standby→standby | healthy | rejoin_registration_after_recovery |

## 5. 持久化记录文件

- `elections.jsonl`：完整选举记录（触发时刻/序号/候选集/逐级依据）
- `migrations.json` / `migrations.csv`：任务迁移表
- `role_trajectory.jsonl`：节点角色变化轨迹
- `lease_trajectory.jsonl`：逐节点租约相位迁移轨迹
- `link_trajectory.jsonl`：链路状态变化轨迹
- `sync_segments.jsonl`：同步段台账
- `continuity_report.json`：丢失窗口与重复同步段结论
- `comparison_report.json`：独立参考状态机逐事件核对结果
- `validation_report.json` / `node_link_model.json` / `run_summary.json`
