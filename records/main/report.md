# 故障转移推演报告 · main

- 观测站：碳通量观测站-多点位高频同步主推演样本
- 固定种子：`20261206`；逻辑 horizon：150；租约时长/宽限：60/8 ticks
- 事件数：537；逻辑时刻数：111；同步段数：112
- 参考状态机逐事件核对：**match**（分歧数 0）

## 1. 选举与协调者变更

### E1 @逻辑时刻 48（事件序号 169）

- 触发原因：`heartbeat_loss`；协调者 N1 连续 3 次心跳丢失达到阈值 3（事件 seq=169）
- 原协调者：`N1`；参与竞选集合：`N2, N3, N4`
- **新协调者：`N2`**；决胜依据：`priority`

| 轮次 | 比较层级 | 最大值 | 比较前存活 | 比较后存活 | 被淘汰 |
| --- | --- | --- | --- | --- | --- |
| 1 | priority | 90 | N2, N3, N4 | N2 | N3=80; N4=70 |

排除明细：
| 节点 | 排除原因 |
| --- | --- |
| N1 | outgoing_coordinator; node_faulted; health_below_min_health_50 |

### E2 @逻辑时刻 72（事件序号 254）

- 触发原因：`heartbeat_loss`；协调者 N2 连续 3 次心跳丢失达到阈值 3（事件 seq=254）
- 原协调者：`N2`；参与竞选集合：`N3, N4`
- **新协调者：`N3`**；决胜依据：`priority`

| 轮次 | 比较层级 | 最大值 | 比较前存活 | 比较后存活 | 被淘汰 |
| --- | --- | --- | --- | --- | --- |
| 1 | priority | 80 | N3, N4 | N3 | N4=70 |

排除明细：
| 节点 | 排除原因 |
| --- | --- |
| N1 | node_faulted; health_below_min_health_50 |
| N2 | outgoing_coordinator; node_faulted; health_below_min_health_50 |

### E3 @逻辑时刻 135（事件序号 478）

- 触发原因：`lease_expiry`；协调者 N3 租约在逻辑时刻 135 到期（expires_at=135）
- 原协调者：`N3`；参与竞选集合：`N1, N2, N4`
- **新协调者：`N1`**；决胜依据：`priority`

| 轮次 | 比较层级 | 最大值 | 比较前存活 | 比较后存活 | 被淘汰 |
| --- | --- | --- | --- | --- | --- |
| 1 | priority | 100 | N1, N2, N4 | N1 | N2=90; N4=70 |

排除明细：
| 节点 | 排除原因 |
| --- | --- |
| N3 | outgoing_coordinator; lease_expired |

## 2. 任务迁移表（按分片依赖先行排序）

| 选举 | 时刻 | 事件序 | 顺序 | 分片 | 归属站点 | 原节点 | 新节点 | 迁移前位点 | 迁移后位点 | 续接结果 | 确认方式 | 依赖门禁 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 48 | 169 | 1 | S1_RAW | N1 | N1 | N2 | 20 | 24 | skip_head | head_resume_unconfirmed | 是 |
| E1 | 48 | 169 | 2 | S2_TURB | N2 | N1 | N2 | 20 | 20 | fresh | live_confirmation_at_owner_site | 是 |
| E1 | 48 | 169 | 3 | S3_CO2 | N3 | N1 | N2 | 20 | 20 | fresh | live_confirmation_at_owner_site | 是 |
| E1 | 48 | 169 | 4 | S4_CH4 | N4 | N1 | N2 | 20 | 20 | fresh | live_confirmation_at_owner_site | 是 |
| E2 | 72 | 254 | 1 | S1_RAW | N1 | N2 | N3 | 32 | 36 | skip_head | head_resume_unconfirmed | 是 |
| E2 | 72 | 254 | 2 | S2_TURB | N2 | N2 | N3 | 32 | 36 | skip_head | head_resume_unconfirmed | 是 |
| E2 | 72 | 254 | 3 | S3_CO2 | N3 | N2 | N3 | 32 | 32 | fresh | live_confirmation_at_owner_site | 是 |
| E2 | 72 | 254 | 4 | S4_CH4 | N4 | N2 | N3 | 32 | 32 | fresh | live_confirmation_at_owner_site | 是 |
| E3 | 135 | 478 | 1 | S1_RAW | N1 | N3 | N1 | 65 | 65 | fresh | live_confirmation_at_owner_site | 是 |
| E3 | 135 | 478 | 2 | S2_TURB | N2 | N3 | N1 | 65 | 65 | fresh | live_confirmation_at_owner_site | 是 |
| E3 | 135 | 478 | 3 | S3_CO2 | N3 | N3 | N1 | 65 | 65 | fresh | live_confirmation_at_owner_site | 是 |
| E3 | 135 | 478 | 4 | S4_CH4 | N4 | N3 | N1 | 65 | 65 | fresh | live_confirmation_at_owner_site | 是 |

## 3. 故障转移窗口与同步连续性

| 选举 | 触发时刻 | 事件序 | 触发类型 | 原节点 | 新节点 | 窗口起 | 窗口止 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 48 | 169 | heartbeat_loss | N1 | N2 | 42 | 48 | 已恢复接管 |
| E2 | 72 | 254 | heartbeat_loss | N2 | N3 | 66 | 72 | 已恢复接管 |
| E3 | 135 | 478 | lease_expiry | N3 | N1 | 135 | 135 | 已恢复接管 |

- 丢失窗口：**3** 段，共 12 个到达点；受影响分片：`S1_RAW, S2_TURB`
- 重复同步段：**0** 段，共 0 个序号点；受影响分片：`无`

### 丢失窗口明细

| 编号 | 分片 | 序号区间 | 起始时刻 | 结束时刻 | 点数 | 关联选举 |
| --- | --- | --- | --- | --- | --- | --- |
| L1 | S1_RAW | 21..24 | 42 | 48 | 4 | E1 |
| L2 | S1_RAW | 33..36 | 66 | 72 | 4 | E2 |
| L3 | S2_TURB | 33..36 | 66 | 72 | 4 | E2 |

## 4. 节点角色变化轨迹（摘要）

| 时刻 | 事件序 | 节点 | 角色变化 | 节点状态 | 原因/依据 |
| --- | --- | --- | --- | --- | --- |
| 0 | 1 | N1 | unregistered→coordinator | healthy | initial_coordinator_from_inventory |
| 0 | 2 | N2 | unregistered→standby | healthy | node_registered |
| 0 | 3 | N3 | unregistered→standby | healthy | node_registered |
| 0 | 4 | N4 | unregistered→standby | healthy | node_registered |
| 42 | 148 | N1 | coordinator→offline | faulted | node_fault:主协调节点失联/崩溃 |
| 48 | 169 | N2 | standby→candidate | healthy | election_campaign:E1 |
| 48 | 169 | N3 | standby→candidate | healthy | election_campaign:E1 |
| 48 | 169 | N4 | standby→candidate | healthy | election_campaign:E1 |
| 48 | 169 | N2 | candidate→coordinator | healthy | elected:E1:priority |
| 48 | 169 | N3 | candidate→standby | healthy | election_lost:E1 |
| 48 | 169 | N4 | candidate→standby | healthy | election_lost:E1 |
| 66 | 232 | N2 | coordinator→offline | faulted | node_fault:副协调节点失联/崩溃 |
| 72 | 254 | N3 | standby→candidate | healthy | election_campaign:E2 |
| 72 | 254 | N4 | standby→candidate | healthy | election_campaign:E2 |
| 72 | 254 | N3 | candidate→coordinator | healthy | elected:E2:priority |
| 72 | 254 | N4 | candidate→standby | healthy | election_lost:E2 |
| 100 | 356 | N1 | offline→standby | healthy | node_recovered:N1 恢复 |
| 100 | 357 | N1 | standby→standby | healthy | rejoin_registration_after_recovery |
| 120 | 424 | N2 | offline→standby | healthy | node_recovered:N2 恢复 |
| 120 | 425 | N2 | standby→standby | healthy | rejoin_registration_after_recovery |
| 135 | 478 | N1 | standby→candidate | healthy | election_campaign:E3 |
| 135 | 478 | N2 | standby→candidate | healthy | election_campaign:E3 |
| 135 | 478 | N4 | standby→candidate | healthy | election_campaign:E3 |
| 135 | 478 | N1 | candidate→coordinator | healthy | elected:E3:priority |
| 135 | 478 | N2 | candidate→standby | healthy | election_lost:E3 |
| 135 | 478 | N4 | candidate→standby | healthy | election_lost:E3 |
| 135 | 478 | N3 | coordinator→standby | healthy | coordinator_demoted:E3:lease_expiry |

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
