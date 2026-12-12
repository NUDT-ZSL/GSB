# 本地事件总线分发裁决内核 — 设计说明

## 1. 运行形态

纯 Python 标准库实现（`sqlite3`、`csv`、`array`、`heapq`、`random`、`resource`），
无第三方依赖，在 WSL Ubuntu 自带 Python 上可直接反复运行。

六个命令：

- `generate`：按题面字段生成消息流、组配额、槽位、配额变更、抢占/重排队/投递占位文件；
- `simulate`：内核按确定性规则推进，导出权威抢占、重排队、投递记录并落 SQLite；
- `audit`：重放业务方提供的声明与投递记录，逐条对账，矛盾/缺失/重复写入 `findings`；
- `verify`：独立核验器，不引用引擎内存状态，只从输入文件与 SQLite 重算全部口径；
- `query`：只读按组/按消息回查，不修改任何债务账目；
- `bench`：端到端测量耗时与峰值常驻内存，判定落入哪一档资源组合。

## 2. 确定性推进语义

每个逻辑时刻（轮次，tick）按固定次序推进，模拟与审计共用同一条代码路径：

1. 应用配额变更（`config_events.csv`）；
2. 处理在途槽位的投递完成/失败（先完成、后抢占，边界时刻次序确定）；
3. 新到达消息入组队列；
4. 处理抢占与重排队声明（抢占先于同轮投递）；
5. 按公平配额信用选择组，把消息投入空闲槽位；
6. 记录积压水位快照。

服务时长与失败判定由种子哈希派生（`_hash_unit`），不依赖易漂移的随机数消耗顺序，
因此同一输入在任意机器、任意次数运行都得到逐轮一致的结果。

## 3. 组内排序与抢占重排队

- 组间选择只看公平信用，**优先级仅决定组内次序**，任何组都无法靠无条件优先权取得份额。
- 组内排序键 `order_key = (-priority, enq_seq)`：优先级降序、入队序号（等待时长）升序。
- 每组维护新到 FIFO 与重排队堆，二者按同一排序键合并出队。
- 抢占只在槽位占满时成立，抢占者优先级必须严格高于受害者；
  受害者按**原优先级与原入队序号**重排回本组，等待时长保留，次序不会反转。
- 抢占发生时固化 `preemption_queue_snapshot`：受害者组当时完整排队清单与受害者落点，
  核验器据此独立重算，无需重放难以还原的逐轮在途状态。
- 被抢占消息已扣信用在抢占时退还（`PREEMPT_REFUND`），抢占不构成成功投递。

## 4. 公平债务与饥饿

- 信用以固定点 `SCALE=1_000_000` 表示一个槽位消息单位。
- 每个积压组每轮按权重比例累积信用，封顶 `CAP_FACTOR=2` 个配额周期；
  投递扣减一个单位，抢占退还一个单位。
- 工作保持：常规信用不足但仍有空闲槽位时，给积压组补最小单位再选，避免槽位空转。
- 债务直接取 `debt_ledger` 流水累计，与该组逐轮投递账目同源、恒非负且有界
  （边界 `CAP_FACTOR * SCALE * weight`）。
- 饥饿阈值 `STARVE_K * W / q_g`（权重越高、应得服务越频繁、阈值越短）；
  仅当积压组连续超过该阈值既无投递也无在途服务才判饥饿。

## 5. 数据落盘与回查

SQLite 表（见 `bus_adjudicator/db.py`）：

- `dispatch_seq`：逐轮投递序列与每条消息归属组；
- `message_trace`：消息全生命周期、尝试次数、被抢占次数、最终状态；
- `preemptions` + `preemption_queue_snapshot`：抢占裁决依据、优先级关系、
  重排位置、最终重投递轮次、当时排队清单；
- `debt_ledger` + `group_summary`：逐笔债务变化与整批收敛结论；
- `backlog_snapshot` + `quota_tier_summary`：积压水位与配额档位对应（不参与投递选择）；
- `findings`：审计对账发现；`run_metrics`：资源与计数指标。

`query` 全部走只读 SELECT，单组回查不触碰其余组账目。

## 6. 资源控制

- 消息属性、状态、信用、到达表均用紧凑 `array`，不使用逐消息 Python 对象；
- 抢占预算用扁平 `array` + 每轮偏移，避免逐 tick 建 list；
- 模拟事件（投递/抢占/重排队）增量写临时 CSV，不整批驻留；
- 抢占记录、投递序列、债务流水、水位快照均经 `BatchWriter` 分批 executemany；
- 独立核验器基于 SQL 聚合与紧凑数组，峰值常驻内存与引擎同量级。

两档组合界限（题面第 6 项）：

- 峰值 RSS ≤ 384 MiB：耗时 ≤ 240 秒；
- 384 MiB < 峰值 RSS ≤ 768 MiB：耗时 ≤ 160 秒；
- 峰值 RSS 不得超过 768 MiB、耗时不得超过 240 秒。

实测 60 万消息 / 24 组 / 突发 5 倍：峰值约 119 MiB、耗时约 58 秒，稳定落在第一档。

## 7. 验收口径映射

| 业务要求 | 核验字段（`verdict.json -> independent_verification.checks`） |
| --- | --- |
| 1 无未投递未排队、次序无反转 | `undelivered_unqueued`, `requeue_order_inversions` |
| 2 债务收敛、无饥饿、无零份额 | `debt_out_of_bound`, `starved_groups`, `zero_share_groups` |
| 3 被抢占恰投一次、无重复丢失 | `preempted_not_delivered_once`, `duplicate_delivery_records` |
| 4 按组账目一致 | `per_group_account_mismatch`, `debt_ledger_mismatch` |
| 5 抢占依据完整不矛盾 | `preempt_basis_bad`, `error_findings` |
| 8 水位自洽、档位组数守恒 | `backlog_inconsistent`, `quota_tier_group_mismatch` |

全部计数为 0 且 `passed=true` 即达标；审计模式下任何对账矛盾都会使对应计数大于 0。
