# 故障转移推演报告 · rejoin

- 观测站：碳通量观测站-恢复重加入复核样本
- 固定种子：`20261206`；逻辑 horizon：90；租约时长/宽限：20/5 ticks
- 事件数：256；逻辑时刻数：69；同步段数：48
- 参考状态机逐事件核对：**match**（分歧数 0）

## 1. 选举与协调者变更

### E1 @逻辑时刻 18（事件序号 52）

- 触发原因：`heartbeat_loss`；协调者 N1 连续 3 次心跳丢失达到阈值 3（事件 seq=52）
- 原协调者：`N1`；参与竞选集合：`N2, N3`
- **新协调者：`N2`**；决胜依据：`priority`

| 轮次 | 比较层级 | 最大值 | 比较前存活 | 比较后存活 | 被淘汰 |
| --- | --- | --- | --- | --- | --- |
| 1 | priority | 90 | N2, N3 | N2 | N3=80 |

排除明细：
| 节点 | 排除原因 |
| --- | --- |
| N1 | outgoing_coordinator; node_faulted; health_below_min_health_50 |

### E2 @逻辑时刻 48（事件序号 137）

- 触发原因：`lease_expiry`；协调者 N2 租约在逻辑时刻 48 到期（expires_at=48）
- 原协调者：`N2`；参与竞选集合：`N1, N3`
- **新协调者：`N1`**；决胜依据：`priority`

| 轮次 | 比较层级 | 最大值 | 比较前存活 | 比较后存活 | 被淘汰 |
| --- | --- | --- | --- | --- | --- |
| 1 | priority | 100 | N1, N3 | N1 | N3=80 |

排除明细：
| 节点 | 排除原因 |
| --- | --- |
| N2 | outgoing_coordinator; node_faulted; health_below_min_health_50; lease_expired |

## 2. 任务迁移表（按分片依赖先行排序）

| 选举 | 时刻 | 事件序 | 顺序 | 分片 | 归属站点 | 原节点 | 新节点 | 迁移前位点 | 迁移后位点 | 续接结果 | 确认方式 | 依赖门禁 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 18 | 52 | 1 | S1_RAW | N1 | N1 | N2 | 5 | 2 | rollback | last_heartbeat_checkpoint | 是 |
| E1 | 18 | 52 | 2 | S2_FLUX | N2 | N1 | N2 | 5 | 5 | fresh | live_confirmation_at_owner_site | 是 |
| E1 | 18 | 52 | 3 | S3_CO2 | N3 | N1 | N2 | 5 | 5 | fresh | live_confirmation_at_owner_site | 是 |
| E2 | 48 | 137 | 1 | S1_RAW | N1 | N2 | N1 | 20 | 20 | fresh | live_confirmation_at_owner_site | 是 |
| E2 | 48 | 137 | 2 | S2_FLUX | N2 | N2 | N1 | 20 | 17 | rollback | last_heartbeat_checkpoint | 是 |
| E2 | 48 | 137 | 3 | S3_CO2 | N3 | N2 | N1 | 20 | 20 | fresh | live_confirmation_at_owner_site | 是 |

## 3. 故障转移窗口与同步连续性

| 选举 | 触发时刻 | 事件序 | 触发类型 | 原节点 | 新节点 | 窗口起 | 窗口止 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 18 | 52 | heartbeat_loss | N1 | N2 | 12 | 18 | 已恢复接管 |
| E2 | 48 | 137 | lease_expiry | N2 | N1 | 42 | 48 | 已恢复接管 |

- 丢失窗口：**0** 段，共 0 个到达点；受影响分片：`无`
- 重复同步段：**2** 段，共 6 个序号点；受影响分片：`S1_RAW, S2_FLUX`

### 重复同步段明细

| 编号 | 分片 | 回退序号区间 | 数据时间区间 | 原始节点/段 | 重放节点/段 | 重放时刻 | 回退前→后 | 关联选举 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| D1 | S1_RAW | 3..5 | 6..10 | N1/SG0004 | N2/SG0007 | 20 | 5→2 | E1 |
| D2 | S2_FLUX | 18..20 | 36..40 | N2/SG0020 | N1/SG0023 | 50 | 20→17 | E2 |

## 4. 节点角色变化轨迹（摘要）

| 时刻 | 事件序 | 节点 | 角色变化 | 节点状态 | 原因/依据 |
| --- | --- | --- | --- | --- | --- |
| 0 | 1 | N1 | unregistered→coordinator | healthy | initial_coordinator_from_inventory |
| 0 | 2 | N2 | unregistered→standby | healthy | node_registered |
| 0 | 3 | N3 | unregistered→standby | healthy | node_registered |
| 12 | 36 | N1 | coordinator→offline | faulted | node_fault:主协调者崩溃 |
| 18 | 52 | N2 | standby→candidate | healthy | election_campaign:E1 |
| 18 | 52 | N3 | standby→candidate | healthy | election_campaign:E1 |
| 18 | 52 | N2 | candidate→coordinator | healthy | elected:E1:priority |
| 18 | 52 | N3 | candidate→standby | healthy | election_lost:E1 |
| 30 | 86 | N1 | offline→standby | healthy | node_recovered:N1 硬件恢复 |
| 30 | 87 | N1 | standby→standby | healthy | rejoin_registration_after_recovery |
| 42 | 120 | N2 | coordinator→offline | faulted | node_fault:副协调者崩溃 |
| 48 | 137 | N1 | standby→candidate | healthy | election_campaign:E2 |
| 48 | 137 | N3 | standby→candidate | healthy | election_campaign:E2 |
| 48 | 137 | N1 | candidate→coordinator | healthy | elected:E2:priority |
| 48 | 137 | N3 | candidate→standby | healthy | election_lost:E2 |
| 60 | 171 | N2 | offline→standby | healthy | node_recovered:N2 硬件恢复 |
| 60 | 172 | N2 | standby→standby | healthy | rejoin_registration_after_recovery |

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
