# 故障转移推演报告 · lease_critical

- 观测站：碳通量观测站-租约临界复核样本
- 固定种子：`20261206`；逻辑 horizon：40；租约时长/宽限：10/3 ticks
- 事件数：154；逻辑时刻数：41；同步段数：20
- 参考状态机逐事件核对：**match**（分歧数 0）

## 1. 选举与协调者变更

### E1 @逻辑时刻 17（事件序号 66）

- 触发原因：`lease_expiry`；协调者 N1 租约在逻辑时刻 17 到期（expires_at=17）
- 原协调者：`N1`；参与竞选集合：`N2, N3`
- **新协调者：`N2`**；决胜依据：`priority`

| 轮次 | 比较层级 | 最大值 | 比较前存活 | 比较后存活 | 被淘汰 |
| --- | --- | --- | --- | --- | --- |
| 1 | priority | 80 | N2, N3 | N2 | N3=70 |

排除明细：
| 节点 | 排除原因 |
| --- | --- |
| N1 | outgoing_coordinator; lease_expired |

## 2. 任务迁移表（按分片依赖先行排序）

| 选举 | 时刻 | 事件序 | 顺序 | 分片 | 归属站点 | 原节点 | 新节点 | 迁移前位点 | 迁移后位点 | 续接结果 | 确认方式 | 依赖门禁 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 17 | 66 | 1 | S1_RAW | N1 | N1 | N2 | 16 | 16 | fresh | live_confirmation_at_owner_site | 是 |
| E1 | 17 | 66 | 2 | S2_FLUX | N2 | N1 | N2 | 16 | 16 | fresh | live_confirmation_at_owner_site | 是 |

## 3. 故障转移窗口与同步连续性

| 选举 | 触发时刻 | 事件序 | 触发类型 | 原节点 | 新节点 | 窗口起 | 窗口止 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 | 17 | 66 | lease_expiry | N1 | N2 | 17 | 17 | 已恢复接管 |

- 丢失窗口：**0** 段，共 0 个到达点；受影响分片：`无`
- 重复同步段：**0** 段，共 0 个序号点；受影响分片：`无`

## 4. 节点角色变化轨迹（摘要）

| 时刻 | 事件序 | 节点 | 角色变化 | 节点状态 | 原因/依据 |
| --- | --- | --- | --- | --- | --- |
| 0 | 1 | N1 | unregistered→coordinator | healthy | initial_coordinator_from_inventory |
| 0 | 2 | N2 | unregistered→standby | healthy | node_registered |
| 0 | 3 | N3 | unregistered→standby | healthy | node_registered |
| 17 | 66 | N2 | standby→candidate | healthy | election_campaign:E1 |
| 17 | 66 | N3 | standby→candidate | healthy | election_campaign:E1 |
| 17 | 66 | N2 | candidate→coordinator | healthy | elected:E1:priority |
| 17 | 66 | N3 | candidate→standby | healthy | election_lost:E1 |
| 17 | 66 | N1 | coordinator→standby | healthy | coordinator_demoted:E1:lease_expiry |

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
