# 样本交接事务流诊断报告

- Run ID：`RUN-20261208-a433d07328188d87`
- 固定种子：`20261208`；批次：`BATCH-QC-20261208`
- 逻辑时钟：`logical_event_sequence`；逻辑终点：`68`
- 场景指纹：`a433d07328188d879e4806af8c35d3b9a2a275e4d0370bf1a03b54c251c211ed`
- 验收检查：11/11 通过

## 1. 两次汇总差异定位

- 指标：`submitted_count`
- Q-SUMMARY-BEFORE：SV3（逻辑时刻 14），汇总值 **1**
- Q-SUMMARY-AFTER：SV4（逻辑时刻 19），汇总值 **2**
- 数值差异：**1**；首个差异位置：**1**；首差异条码：**`BC-HO-001`**
- 结论：同一批次两次汇总值由 1 变为 2，差异位于快照 SV3 → SV4 的提交边界；首个差异行是 BC-HO-001。前一次读取时关键交接写入尚未提交并被归类为未提交写入，后一次读取已包含对应提交。

| 位置 | 条码 | 字段 | 前状态 | 后状态 | 责任事务/提交序 |
| --- | --- | --- | --- | --- | --- |
| 1 | BC-HO-001 | handover_status,qc_result,receiver,submission_slot | 待交接 | 已提交交接 | T-DUP-SUBMIT@4拍(commit seq 19) |
| 7 | BC-HO-010 | batch_slot,handover_status,qc_result,receiver,sample_name |  | 交接中 | T-DUP-SUBMIT@4拍(commit seq 19) |

## 2. 事务时间线与快照版本对照

| 事务 | 开始序 | 开始时刻 | 开始快照 | 隔离 | 优先级 | 结果 | 提交序 | 提交时刻 | 提交快照 | 回滚时刻 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T-BASE-01 | 1 | 1 | SV0 | 可重复读 | P2 | 已提交 | 1 | 5 | SV1 | — |
| T-BASE-02 | 2 | 6 | SV1 | 读已提交 | P1 | 已提交 | 2 | 10 | SV2 | — |
| T-UPDATE-03 | 3 | 11 | SV2 | 可重复读 | P2 | 已提交 | 3 | 14 | SV3 | — |
| T-DUP-SUBMIT | 4 | 15 | SV3 | 读已提交 | P1 | 已提交 | 4 | 19 | SV4 | — |
| T-ROLLBACK-INSERT | 5 | 21 | SV4 | 读已提交 | P3 | 已回滚 | — | — | — | 24 |
| T-ROLLBACK-UPDATE | 6 | 26 | SV4 | 可重复读 | P2 | 已回滚 | — | — | — | 28 |
| T-LATE-COMMIT-A | 7 | 30 | SV4 | 读已提交 | P2 | 已提交 | 5 | 34 | SV5 | — |
| T-LATE-COMMIT-B | 8 | 35 | SV5 | 可重复读 | P1 | 已提交 | 6 | 39 | SV6 | — |
| T-LATE-COMMIT-C | 9 | 40 | SV6 | 读已提交 | P3 | 已提交 | 7 | 42 | SV7 | — |
| T-CYC-A | 10 | 45 | SV7 | 可重复读 | P1 | 未结束 | — | — | — | — |
| T-CYC-B | 11 | 47 | SV7 | 读已提交 | P3 | 未结束 | — | — | — | — |
| T-CYC-C | 12 | 49 | SV7 | 可重复读 | P2 | 未结束 | — | — | — | — |
| T-CHAIN-ROOT | 13 | 54 | SV7 | 可重复读 | P1 | 未结束 | — | — | — | — |
| T-CHAIN-MID | 14 | 56 | SV7 | 读已提交 | P2 | 未结束 | — | — | — | — |
| T-CHAIN-LEAF | 15 | 59 | SV7 | 读已提交 | P3 | 未结束 | — | — | — | — |
| T-SHORT-HOLDER | 16 | 62 | SV7 | 读已提交 | P2 | 未结束 | — | — | — | — |
| T-SHORT-WAITER | 17 | 64 | SV7 | 读已提交 | P2 | 未结束 | — | — | — | — |

### 逻辑事件时间线

| 逻辑时刻 | 事件 | 参与者 | 条码 | 快照 | 标识 |
| --- | --- | --- | --- | --- | --- |
| 1 | 事务开始 | T-BASE-01 | — | — | — |
| 2 | 条码写入 | T-BASE-01 | BC-HO-001 | — | OP-BASE-01-01 |
| 3 | 条码写入 | T-BASE-01 | BC-HO-002 | — | OP-BASE-01-02 |
| 4 | 条码写入 | T-BASE-01 | BC-HO-006 | — | OP-BASE-01-03 |
| 5 | 事务提交 | T-BASE-01 | — | — | — |
| 6 | 事务开始 | T-BASE-02 | — | — | — |
| 7 | 条码写入 | T-BASE-02 | BC-HO-007 | — | OP-BASE-02-01 |
| 8 | 条码写入 | T-BASE-02 | BC-HO-006 | — | OP-BASE-02-02 |
| 9 | 条码写入 | T-BASE-02 | BC-HO-008 | — | OP-BASE-02-03 |
| 10 | 事务提交 | T-BASE-02 | — | — | — |
| 11 | 事务开始 | T-UPDATE-03 | — | — | — |
| 12 | 条码写入 | T-UPDATE-03 | BC-HO-002 | — | OP-UPDATE-03-01 |
| 13 | 条码写入 | T-UPDATE-03 | BC-HO-009 | — | OP-UPDATE-03-02 |
| 14 | 事务提交 | T-UPDATE-03 | — | — | — |
| 15 | 事务开始 | T-DUP-SUBMIT | — | — | — |
| 16 | 条码写入 | T-DUP-SUBMIT | BC-HO-001 | — | OP-DUP-01 |
| 17 | 条码写入 | T-DUP-SUBMIT | BC-HO-010 | — | OP-DUP-02 |
| 18 | 并发读请求 | Q-SUMMARY-BEFORE | — | SV3 | Q-SUMMARY-BEFORE |
| 19 | 事务提交 | T-DUP-SUBMIT | — | — | — |
| 20 | 并发读请求 | Q-SUMMARY-AFTER | — | SV4 | Q-SUMMARY-AFTER |
| 21 | 事务开始 | T-ROLLBACK-INSERT | — | — | — |
| 22 | 条码写入 | T-ROLLBACK-INSERT | BC-HO-003 | — | OP-RB-INS-01 |
| 23 | 条码写入 | T-ROLLBACK-INSERT | BC-HO-004 | — | OP-RB-INS-02 |
| 24 | 事务回滚 | T-ROLLBACK-INSERT | — | — | — |
| 25 | 并发读请求 | Q-ROLLBACK-INSERT | — | SV4 | Q-ROLLBACK-INSERT |
| 26 | 事务开始 | T-ROLLBACK-UPDATE | — | — | — |
| 27 | 条码写入 | T-ROLLBACK-UPDATE | BC-HO-002 | — | OP-RB-UPD-01 |
| 28 | 事务回滚 | T-ROLLBACK-UPDATE | — | — | — |
| 29 | 并发读请求 | Q-ROLLBACK-UPDATE | — | SV4 | Q-ROLLBACK-UPDATE |
| 30 | 事务开始 | T-LATE-COMMIT-A | — | — | — |
| 31 | 条码写入 | T-LATE-COMMIT-A | BC-HO-002 | — | OP-LATE-A-01 |
| 32 | 条码写入 | T-LATE-COMMIT-A | BC-HO-007 | — | OP-LATE-A-02 |
| 33 | 条码写入 | T-LATE-COMMIT-A | BC-HO-011 | — | OP-LATE-A-03 |
| 34 | 事务提交 | T-LATE-COMMIT-A | — | — | — |
| 35 | 事务开始 | T-LATE-COMMIT-B | — | — | — |
| 36 | 条码写入 | T-LATE-COMMIT-B | BC-HO-008 | — | OP-LATE-B-01 |
| 37 | 条码写入 | T-LATE-COMMIT-B | BC-HO-009 | — | OP-LATE-B-02 |
| 38 | 条码写入 | T-LATE-COMMIT-B | BC-HO-010 | — | OP-LATE-B-03 |
| 39 | 事务提交 | T-LATE-COMMIT-B | — | — | — |
| 40 | 事务开始 | T-LATE-COMMIT-C | — | — | — |
| 41 | 条码写入 | T-LATE-COMMIT-C | BC-HO-001 | — | OP-LATE-C-01 |
| 42 | 事务提交 | T-LATE-COMMIT-C | — | — | — |
| 43 | 并发读请求 | Q-RR-STALE-SV2 | — | SV2 | Q-RR-STALE-SV2 |
| 44 | 并发读请求 | Q-CURRENT-FINAL | — | SV7 | Q-CURRENT-FINAL |
| 45 | 事务开始 | T-CYC-A | — | — | — |
| 46 | 条码写入 | T-CYC-A | BC-CYC-A | — | OP-CYC-A-01 |
| 47 | 事务开始 | T-CYC-B | — | — | — |
| 48 | 条码写入 | T-CYC-B | BC-CYC-B | — | OP-CYC-B-01 |
| 49 | 事务开始 | T-CYC-C | — | — | — |
| 50 | 条码写入 | T-CYC-C | BC-CYC-C | — | OP-CYC-C-01 |
| 51 | 行锁等待 | T-CYC-A → T-CYC-B | BC-CYC-B | — | LW-CYC-A-B |
| 52 | 行锁等待 | T-CYC-B → T-CYC-C | BC-CYC-C | — | LW-CYC-B-C |
| 53 | 行锁等待 | T-CYC-C → T-CYC-A | BC-CYC-A | — | LW-CYC-C-A |
| 54 | 事务开始 | T-CHAIN-ROOT | — | — | — |
| 55 | 条码写入 | T-CHAIN-ROOT | BC-LK-ROOT | — | OP-CHAIN-ROOT-01 |
| 56 | 事务开始 | T-CHAIN-MID | — | — | — |
| 57 | 条码写入 | T-CHAIN-MID | BC-LK-MID | — | OP-CHAIN-MID-01 |
| 58 | 行锁等待 | T-CHAIN-MID → T-CHAIN-ROOT | BC-LK-ROOT | — | LW-CHAIN-MID-ROOT |
| 59 | 事务开始 | T-CHAIN-LEAF | — | — | — |
| 60 | 条码写入 | T-CHAIN-LEAF | BC-LK-LEAF | — | OP-CHAIN-LEAF-01 |
| 61 | 行锁等待 | T-CHAIN-LEAF → T-CHAIN-MID | BC-LK-MID | — | LW-CHAIN-LEAF-MID |
| 62 | 事务开始 | T-SHORT-HOLDER | — | — | — |
| 63 | 条码写入 | T-SHORT-HOLDER | BC-LK-SHORT | — | OP-SHORT-H-01 |
| 64 | 事务开始 | T-SHORT-WAITER | — | — | — |
| 65 | 条码写入 | T-SHORT-WAITER | BC-LK-WAIT-OWN | — | OP-SHORT-W-01 |
| 66 | 行锁等待 | T-SHORT-WAITER → T-SHORT-HOLDER | BC-LK-SHORT | — | LW-SHORT-WAIT |
| 67 | 并发读请求 | Q-LOCK-PEAK | — | SV7 | Q-LOCK-PEAK |
| 68 | 并发读请求 | Q-LOCK-RECHECK | — | SV7 | Q-LOCK-RECHECK |

## 3. 读请求快照可见性

### Q-SUMMARY-BEFORE

- 时刻：`seq=18`；隔离：读已提交；声明快照：`SV3`（边界 seq=14）；读时刻提交水位：SV3；绑定校验：通过
- 汇总：`submitted_count=1`，可见行数 6，状态分布 {"交接中": 2, "已提交交接": 1, "待交接": 3}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008, BC-HO-009

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-HO-001 | RV-0016 / T-DUP-SUBMIT | 已提交交接 | 未提交写入 | 候选版本 RV-0016 由 T-DUP-SUBMIT 在逻辑时刻 16 写入；读取发生在逻辑时刻 18，绑定 SV3（快照边界 14），此时写入尚未提交。最终于逻辑时刻 19 提交，但晚于本次读取时刻 18。 |
| BC-HO-002 | RV-0012 / T-UPDATE-03 | 交接中 | 可见 | 候选版本 RV-0012 属于提交序前缀 SV3，是条码 BC-HO-002 的当前可见版本。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV3，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0007 / T-BASE-02 | 交接中 | 可见 | 候选版本 RV-0007 属于提交序前缀 SV3，是条码 BC-HO-007 的当前可见版本。 |
| BC-HO-008 | RV-0009 / T-BASE-02 | 待交接 | 可见 | 候选版本 RV-0009 属于提交序前缀 SV3，是条码 BC-HO-008 的当前可见版本。 |
| BC-HO-009 | RV-0013 / T-UPDATE-03 | 待交接 | 可见 | 候选版本 RV-0013 属于提交序前缀 SV3，是条码 BC-HO-009 的当前可见版本。 |
| BC-HO-010 | RV-0017 / T-DUP-SUBMIT | 交接中 | 未提交写入 | 候选版本 RV-0017 由 T-DUP-SUBMIT 在逻辑时刻 17 写入；读取发生在逻辑时刻 18，绑定 SV3（快照边界 14），此时写入尚未提交。最终于逻辑时刻 19 提交，但晚于本次读取时刻 18。 |

### Q-SUMMARY-AFTER

- 时刻：`seq=20`；隔离：读已提交；声明快照：`SV4`（边界 seq=19）；读时刻提交水位：SV4；绑定校验：通过
- 汇总：`submitted_count=2`，可见行数 7，状态分布 {"交接中": 3, "已提交交接": 2, "待交接": 2}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008, BC-HO-009, BC-HO-010

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-HO-001 | RV-0016 / T-DUP-SUBMIT | 已提交交接 | 可见 | 候选版本 RV-0016 属于提交序前缀 SV4，是条码 BC-HO-001 的当前可见版本。 |
| BC-HO-002 | RV-0012 / T-UPDATE-03 | 交接中 | 可见 | 候选版本 RV-0012 属于提交序前缀 SV4，是条码 BC-HO-002 的当前可见版本。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV4，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0007 / T-BASE-02 | 交接中 | 可见 | 候选版本 RV-0007 属于提交序前缀 SV4，是条码 BC-HO-007 的当前可见版本。 |
| BC-HO-008 | RV-0009 / T-BASE-02 | 待交接 | 可见 | 候选版本 RV-0009 属于提交序前缀 SV4，是条码 BC-HO-008 的当前可见版本。 |
| BC-HO-009 | RV-0013 / T-UPDATE-03 | 待交接 | 可见 | 候选版本 RV-0013 属于提交序前缀 SV4，是条码 BC-HO-009 的当前可见版本。 |
| BC-HO-010 | RV-0017 / T-DUP-SUBMIT | 交接中 | 可见 | 候选版本 RV-0017 属于提交序前缀 SV4，是条码 BC-HO-010 的当前可见版本。 |

### Q-ROLLBACK-INSERT

- 时刻：`seq=25`；隔离：读已提交；声明快照：`SV4`（边界 seq=19）；读时刻提交水位：SV4；绑定校验：通过
- 汇总：`submitted_count=2`，可见行数 7，状态分布 {"交接中": 3, "已提交交接": 2, "待交接": 2}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008, BC-HO-009, BC-HO-010

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-HO-001 | RV-0016 / T-DUP-SUBMIT | 已提交交接 | 可见 | 候选版本 RV-0016 属于提交序前缀 SV4，是条码 BC-HO-001 的当前可见版本。 |
| BC-HO-002 | RV-0012 / T-UPDATE-03 | 交接中 | 可见 | 候选版本 RV-0012 属于提交序前缀 SV4，是条码 BC-HO-002 的当前可见版本。 |
| BC-HO-003 | RV-0022 / T-ROLLBACK-INSERT | 已提交交接 | 已回滚写入 | 候选版本 RV-0022 由 T-ROLLBACK-INSERT 在逻辑时刻 22 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-004 | RV-0023 / T-ROLLBACK-INSERT | 交接中 | 已回滚写入 | 候选版本 RV-0023 由 T-ROLLBACK-INSERT 在逻辑时刻 23 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV4，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0007 / T-BASE-02 | 交接中 | 可见 | 候选版本 RV-0007 属于提交序前缀 SV4，是条码 BC-HO-007 的当前可见版本。 |
| BC-HO-008 | RV-0009 / T-BASE-02 | 待交接 | 可见 | 候选版本 RV-0009 属于提交序前缀 SV4，是条码 BC-HO-008 的当前可见版本。 |
| BC-HO-009 | RV-0013 / T-UPDATE-03 | 待交接 | 可见 | 候选版本 RV-0013 属于提交序前缀 SV4，是条码 BC-HO-009 的当前可见版本。 |
| BC-HO-010 | RV-0017 / T-DUP-SUBMIT | 交接中 | 可见 | 候选版本 RV-0017 属于提交序前缀 SV4，是条码 BC-HO-010 的当前可见版本。 |

### Q-ROLLBACK-UPDATE

- 时刻：`seq=29`；隔离：可重复读；声明快照：`SV4`（边界 seq=19）；读时刻提交水位：SV4；绑定校验：通过
- 汇总：`submitted_count=2`，可见行数 7，状态分布 {"交接中": 3, "已提交交接": 2, "待交接": 2}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008, BC-HO-009, BC-HO-010

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-HO-001 | RV-0016 / T-DUP-SUBMIT | 已提交交接 | 可见 | 候选版本 RV-0016 属于提交序前缀 SV4，是条码 BC-HO-001 的当前可见版本。 |
| BC-HO-002 | RV-0027 / T-ROLLBACK-UPDATE | 已提交交接 | 已回滚写入 | 候选版本 RV-0027 由 T-ROLLBACK-UPDATE 在逻辑时刻 27 写入，该事务已于逻辑时刻 28 回滚；回滚写入不进入提交序行集。 |
| BC-HO-003 | RV-0022 / T-ROLLBACK-INSERT | 已提交交接 | 已回滚写入 | 候选版本 RV-0022 由 T-ROLLBACK-INSERT 在逻辑时刻 22 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-004 | RV-0023 / T-ROLLBACK-INSERT | 交接中 | 已回滚写入 | 候选版本 RV-0023 由 T-ROLLBACK-INSERT 在逻辑时刻 23 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV4，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0007 / T-BASE-02 | 交接中 | 可见 | 候选版本 RV-0007 属于提交序前缀 SV4，是条码 BC-HO-007 的当前可见版本。 |
| BC-HO-008 | RV-0009 / T-BASE-02 | 待交接 | 可见 | 候选版本 RV-0009 属于提交序前缀 SV4，是条码 BC-HO-008 的当前可见版本。 |
| BC-HO-009 | RV-0013 / T-UPDATE-03 | 待交接 | 可见 | 候选版本 RV-0013 属于提交序前缀 SV4，是条码 BC-HO-009 的当前可见版本。 |
| BC-HO-010 | RV-0017 / T-DUP-SUBMIT | 交接中 | 可见 | 候选版本 RV-0017 属于提交序前缀 SV4，是条码 BC-HO-010 的当前可见版本。 |

### Q-RR-STALE-SV2

- 时刻：`seq=43`；隔离：可重复读；声明快照：`SV2`（边界 seq=10）；读时刻提交水位：SV7；绑定校验：通过
- 汇总：`submitted_count=1`，可见行数 5，状态分布 {"交接中": 1, "已提交交接": 1, "待交接": 3}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-HO-001 | RV-0041 / T-LATE-COMMIT-C | update | 版本过旧 | 候选版本 RV-0041 所属事务 T-LATE-COMMIT-C 的提交序为 7（SV7，提交逻辑时刻 42），晚于请求声明的 SV2（边界逻辑时刻 10）；可重复读读视图不会回看到该较新提交。 |
| BC-HO-002 | RV-0031 / T-LATE-COMMIT-A | 已提交交接 | 版本过旧 | 候选版本 RV-0031 所属事务 T-LATE-COMMIT-A 的提交序为 5（SV5，提交逻辑时刻 34），晚于请求声明的 SV2（边界逻辑时刻 10）；可重复读读视图不会回看到该较新提交。 |
| BC-HO-003 | RV-0022 / T-ROLLBACK-INSERT | 已提交交接 | 已回滚写入 | 候选版本 RV-0022 由 T-ROLLBACK-INSERT 在逻辑时刻 22 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-004 | RV-0023 / T-ROLLBACK-INSERT | 交接中 | 已回滚写入 | 候选版本 RV-0023 由 T-ROLLBACK-INSERT 在逻辑时刻 23 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV2，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0032 / T-LATE-COMMIT-A | 已提交交接 | 版本过旧 | 候选版本 RV-0032 所属事务 T-LATE-COMMIT-A 的提交序为 5（SV5，提交逻辑时刻 34），晚于请求声明的 SV2（边界逻辑时刻 10）；可重复读读视图不会回看到该较新提交。 |
| BC-HO-008 | RV-0036 / T-LATE-COMMIT-B | 交接中 | 版本过旧 | 候选版本 RV-0036 所属事务 T-LATE-COMMIT-B 的提交序为 6（SV6，提交逻辑时刻 39），晚于请求声明的 SV2（边界逻辑时刻 10）；可重复读读视图不会回看到该较新提交。 |
| BC-HO-009 | RV-0037 / T-LATE-COMMIT-B | 已提交交接 | 版本过旧 | 候选版本 RV-0037 所属事务 T-LATE-COMMIT-B 的提交序为 6（SV6，提交逻辑时刻 39），晚于请求声明的 SV2（边界逻辑时刻 10）；可重复读读视图不会回看到该较新提交。 |
| BC-HO-010 | RV-0038 / T-LATE-COMMIT-B | delete | 版本过旧 | 候选版本 RV-0038 所属事务 T-LATE-COMMIT-B 的提交序为 6（SV6，提交逻辑时刻 39），晚于请求声明的 SV2（边界逻辑时刻 10）；可重复读读视图不会回看到该较新提交。 |
| BC-HO-011 | RV-0033 / T-LATE-COMMIT-A | 待交接 | 版本过旧 | 候选版本 RV-0033 所属事务 T-LATE-COMMIT-A 的提交序为 5（SV5，提交逻辑时刻 34），晚于请求声明的 SV2（边界逻辑时刻 10）；可重复读读视图不会回看到该较新提交。 |

### Q-CURRENT-FINAL

- 时刻：`seq=44`；隔离：读已提交；声明快照：`SV7`（边界 seq=42）；读时刻提交水位：SV7；绑定校验：通过
- 汇总：`submitted_count=5`，可见行数 7，状态分布 {"交接中": 1, "已提交交接": 5, "待交接": 1}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008, BC-HO-009, BC-HO-011

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-HO-001 | RV-0041 / T-LATE-COMMIT-C | update | 可见 | 候选版本 RV-0041 属于提交序前缀 SV7，是条码 BC-HO-001 的当前可见版本。 |
| BC-HO-002 | RV-0031 / T-LATE-COMMIT-A | 已提交交接 | 可见 | 候选版本 RV-0031 属于提交序前缀 SV7，是条码 BC-HO-002 的当前可见版本。 |
| BC-HO-003 | RV-0022 / T-ROLLBACK-INSERT | 已提交交接 | 已回滚写入 | 候选版本 RV-0022 由 T-ROLLBACK-INSERT 在逻辑时刻 22 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-004 | RV-0023 / T-ROLLBACK-INSERT | 交接中 | 已回滚写入 | 候选版本 RV-0023 由 T-ROLLBACK-INSERT 在逻辑时刻 23 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV7，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0032 / T-LATE-COMMIT-A | 已提交交接 | 可见 | 候选版本 RV-0032 属于提交序前缀 SV7，是条码 BC-HO-007 的当前可见版本。 |
| BC-HO-008 | RV-0036 / T-LATE-COMMIT-B | 交接中 | 可见 | 候选版本 RV-0036 属于提交序前缀 SV7，是条码 BC-HO-008 的当前可见版本。 |
| BC-HO-009 | RV-0037 / T-LATE-COMMIT-B | 已提交交接 | 可见 | 候选版本 RV-0037 属于提交序前缀 SV7，是条码 BC-HO-009 的当前可见版本。 |
| BC-HO-010 | RV-0038 / T-LATE-COMMIT-B | delete | 可见 | 删除版本 RV-0038 已在 SV7 生效，条码 BC-HO-010 的当前行按删除处理。 |
| BC-HO-011 | RV-0033 / T-LATE-COMMIT-A | 待交接 | 可见 | 候选版本 RV-0033 属于提交序前缀 SV7，是条码 BC-HO-011 的当前可见版本。 |

### Q-LOCK-PEAK

- 时刻：`seq=67`；隔离：读已提交；声明快照：`SV7`（边界 seq=42）；读时刻提交水位：SV7；绑定校验：通过
- 汇总：`submitted_count=5`，可见行数 7，状态分布 {"交接中": 1, "已提交交接": 5, "待交接": 1}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008, BC-HO-009, BC-HO-011

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-CYC-A | RV-0046 / T-CYC-A | 交接中 | 未提交写入 | 候选版本 RV-0046 由 T-CYC-A 在逻辑时刻 46 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-CYC-B | RV-0048 / T-CYC-B | 交接中 | 未提交写入 | 候选版本 RV-0048 由 T-CYC-B 在逻辑时刻 48 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-CYC-C | RV-0050 / T-CYC-C | 交接中 | 未提交写入 | 候选版本 RV-0050 由 T-CYC-C 在逻辑时刻 50 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-HO-001 | RV-0041 / T-LATE-COMMIT-C | update | 可见 | 候选版本 RV-0041 属于提交序前缀 SV7，是条码 BC-HO-001 的当前可见版本。 |
| BC-HO-002 | RV-0031 / T-LATE-COMMIT-A | 已提交交接 | 可见 | 候选版本 RV-0031 属于提交序前缀 SV7，是条码 BC-HO-002 的当前可见版本。 |
| BC-HO-003 | RV-0022 / T-ROLLBACK-INSERT | 已提交交接 | 已回滚写入 | 候选版本 RV-0022 由 T-ROLLBACK-INSERT 在逻辑时刻 22 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-004 | RV-0023 / T-ROLLBACK-INSERT | 交接中 | 已回滚写入 | 候选版本 RV-0023 由 T-ROLLBACK-INSERT 在逻辑时刻 23 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV7，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0032 / T-LATE-COMMIT-A | 已提交交接 | 可见 | 候选版本 RV-0032 属于提交序前缀 SV7，是条码 BC-HO-007 的当前可见版本。 |
| BC-HO-008 | RV-0036 / T-LATE-COMMIT-B | 交接中 | 可见 | 候选版本 RV-0036 属于提交序前缀 SV7，是条码 BC-HO-008 的当前可见版本。 |
| BC-HO-009 | RV-0037 / T-LATE-COMMIT-B | 已提交交接 | 可见 | 候选版本 RV-0037 属于提交序前缀 SV7，是条码 BC-HO-009 的当前可见版本。 |
| BC-HO-010 | RV-0038 / T-LATE-COMMIT-B | delete | 可见 | 删除版本 RV-0038 已在 SV7 生效，条码 BC-HO-010 的当前行按删除处理。 |
| BC-HO-011 | RV-0033 / T-LATE-COMMIT-A | 待交接 | 可见 | 候选版本 RV-0033 属于提交序前缀 SV7，是条码 BC-HO-011 的当前可见版本。 |
| BC-LK-LEAF | RV-0060 / T-CHAIN-LEAF | 待交接 | 未提交写入 | 候选版本 RV-0060 由 T-CHAIN-LEAF 在逻辑时刻 60 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-MID | RV-0057 / T-CHAIN-MID | 交接中 | 未提交写入 | 候选版本 RV-0057 由 T-CHAIN-MID 在逻辑时刻 57 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-ROOT | RV-0055 / T-CHAIN-ROOT | 交接中 | 未提交写入 | 候选版本 RV-0055 由 T-CHAIN-ROOT 在逻辑时刻 55 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-SHORT | RV-0063 / T-SHORT-HOLDER | 交接中 | 未提交写入 | 候选版本 RV-0063 由 T-SHORT-HOLDER 在逻辑时刻 63 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-WAIT-OWN | RV-0065 / T-SHORT-WAITER | 待交接 | 未提交写入 | 候选版本 RV-0065 由 T-SHORT-WAITER 在逻辑时刻 65 写入；读取发生在逻辑时刻 67，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |

### Q-LOCK-RECHECK

- 时刻：`seq=68`；隔离：读已提交；声明快照：`SV7`（边界 seq=42）；读时刻提交水位：SV7；绑定校验：通过
- 汇总：`submitted_count=5`，可见行数 7，状态分布 {"交接中": 1, "已提交交接": 5, "待交接": 1}
- 可见条码：BC-HO-001, BC-HO-002, BC-HO-006, BC-HO-007, BC-HO-008, BC-HO-009, BC-HO-011

| 条码 | 候选版本/事务 | 候选状态 | 判定 | 原因解释 |
| --- | --- | --- | --- | --- |
| BC-CYC-A | RV-0046 / T-CYC-A | 交接中 | 未提交写入 | 候选版本 RV-0046 由 T-CYC-A 在逻辑时刻 46 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-CYC-B | RV-0048 / T-CYC-B | 交接中 | 未提交写入 | 候选版本 RV-0048 由 T-CYC-B 在逻辑时刻 48 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-CYC-C | RV-0050 / T-CYC-C | 交接中 | 未提交写入 | 候选版本 RV-0050 由 T-CYC-C 在逻辑时刻 50 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-HO-001 | RV-0041 / T-LATE-COMMIT-C | update | 可见 | 候选版本 RV-0041 属于提交序前缀 SV7，是条码 BC-HO-001 的当前可见版本。 |
| BC-HO-002 | RV-0031 / T-LATE-COMMIT-A | 已提交交接 | 可见 | 候选版本 RV-0031 属于提交序前缀 SV7，是条码 BC-HO-002 的当前可见版本。 |
| BC-HO-003 | RV-0022 / T-ROLLBACK-INSERT | 已提交交接 | 已回滚写入 | 候选版本 RV-0022 由 T-ROLLBACK-INSERT 在逻辑时刻 22 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-004 | RV-0023 / T-ROLLBACK-INSERT | 交接中 | 已回滚写入 | 候选版本 RV-0023 由 T-ROLLBACK-INSERT 在逻辑时刻 23 写入，该事务已于逻辑时刻 24 回滚；回滚写入不进入提交序行集。 |
| BC-HO-006 | RV-0008 / T-BASE-02 | update | 可见 | 候选版本 RV-0008 属于提交序前缀 SV7，是条码 BC-HO-006 的当前可见版本。 |
| BC-HO-007 | RV-0032 / T-LATE-COMMIT-A | 已提交交接 | 可见 | 候选版本 RV-0032 属于提交序前缀 SV7，是条码 BC-HO-007 的当前可见版本。 |
| BC-HO-008 | RV-0036 / T-LATE-COMMIT-B | 交接中 | 可见 | 候选版本 RV-0036 属于提交序前缀 SV7，是条码 BC-HO-008 的当前可见版本。 |
| BC-HO-009 | RV-0037 / T-LATE-COMMIT-B | 已提交交接 | 可见 | 候选版本 RV-0037 属于提交序前缀 SV7，是条码 BC-HO-009 的当前可见版本。 |
| BC-HO-010 | RV-0038 / T-LATE-COMMIT-B | delete | 可见 | 删除版本 RV-0038 已在 SV7 生效，条码 BC-HO-010 的当前行按删除处理。 |
| BC-HO-011 | RV-0033 / T-LATE-COMMIT-A | 待交接 | 可见 | 候选版本 RV-0033 属于提交序前缀 SV7，是条码 BC-HO-011 的当前可见版本。 |
| BC-LK-LEAF | RV-0060 / T-CHAIN-LEAF | 待交接 | 未提交写入 | 候选版本 RV-0060 由 T-CHAIN-LEAF 在逻辑时刻 60 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-MID | RV-0057 / T-CHAIN-MID | 交接中 | 未提交写入 | 候选版本 RV-0057 由 T-CHAIN-MID 在逻辑时刻 57 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-ROOT | RV-0055 / T-CHAIN-ROOT | 交接中 | 未提交写入 | 候选版本 RV-0055 由 T-CHAIN-ROOT 在逻辑时刻 55 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-SHORT | RV-0063 / T-SHORT-HOLDER | 交接中 | 未提交写入 | 候选版本 RV-0063 由 T-SHORT-HOLDER 在逻辑时刻 63 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |
| BC-LK-WAIT-OWN | RV-0065 / T-SHORT-WAITER | 待交接 | 未提交写入 | 候选版本 RV-0065 由 T-SHORT-WAITER 在逻辑时刻 65 写入；读取发生在逻辑时刻 68，绑定 SV7（快照边界 42），此时写入尚未提交。截至诊断终点仍未提交或回滚，行锁仍由该事务持有。 |

## 4. 行锁等待图、等待链与裁决

诊断逻辑终点 `seq=68`；超时阈值 `6` 逻辑拍；长持锁阈值 `10` 逻辑拍。

### 写写冲突边

| 冲突 | 时刻 | 等待事务 | 持有者 | 条码 | 等待时长 | 持有者持锁 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LW-CYC-A-B | 51 | T-CYC-A | T-CYC-B | BC-CYC-B | 17 | 20 | active |
| LW-CYC-B-C | 52 | T-CYC-B | T-CYC-C | BC-CYC-C | 16 | 18 | active |
| LW-CYC-C-A | 53 | T-CYC-C | T-CYC-A | BC-CYC-A | 15 | 22 | active |
| LW-CHAIN-MID-ROOT | 58 | T-CHAIN-MID | T-CHAIN-ROOT | BC-LK-ROOT | 10 | 13 | active |
| LW-CHAIN-LEAF-MID | 61 | T-CHAIN-LEAF | T-CHAIN-MID | BC-LK-MID | 7 | 11 | active |
| LW-SHORT-WAIT | 66 | T-SHORT-WAITER | T-SHORT-HOLDER | BC-LK-SHORT | 2 | 5 | active |

### 等待环

- `CYCLE-01`：T-CYC-A → T-CYC-B → T-CYC-C → T-CYC-A
  - 环上条码：BC-CYC-A, BC-CYC-B, BC-CYC-C
  - 选定受害者：`T-CYC-B`，裁决分 `320.0`

### 等待链与持有者时长

| 链 ID | 被阻塞事务 | 等待链 | 直接首个持有者 | 链根持有者 | 环 |
| --- | --- | --- | --- | --- | --- |
| CHAIN-T-CHAIN-LEAF-01 | T-CHAIN-LEAF | T-CHAIN-LEAF → T-CHAIN-MID(BC-LK-MID, 持锁 11 逻辑拍) → T-CHAIN-ROOT(BC-LK-ROOT, 持锁 13 逻辑拍) | T-CHAIN-MID | T-CHAIN-ROOT | — |
| CHAIN-T-CHAIN-MID-01 | T-CHAIN-MID | T-CHAIN-MID → T-CHAIN-ROOT(BC-LK-ROOT, 持锁 13 逻辑拍) | T-CHAIN-ROOT | T-CHAIN-ROOT | — |
| CHAIN-T-CYC-A-01 | T-CYC-A | T-CYC-A → T-CYC-B(BC-CYC-B, 持锁 20 逻辑拍) → T-CYC-C(BC-CYC-C, 持锁 18 逻辑拍) → T-CYC-A(BC-CYC-A, 持锁 22 逻辑拍) | T-CYC-B | — | CYCLE-01 |
| CHAIN-T-CYC-B-01 | T-CYC-B | T-CYC-B → T-CYC-C(BC-CYC-C, 持锁 18 逻辑拍) → T-CYC-A(BC-CYC-A, 持锁 22 逻辑拍) → T-CYC-B(BC-CYC-B, 持锁 20 逻辑拍) | T-CYC-C | — | CYCLE-01 |
| CHAIN-T-CYC-C-01 | T-CYC-C | T-CYC-C → T-CYC-A(BC-CYC-A, 持锁 22 逻辑拍) → T-CYC-B(BC-CYC-B, 持锁 20 逻辑拍) → T-CYC-C(BC-CYC-C, 持锁 18 逻辑拍) | T-CYC-A | — | CYCLE-01 |
| CHAIN-T-SHORT-WAITER-01 | T-SHORT-WAITER | T-SHORT-WAITER → T-SHORT-HOLDER(BC-LK-SHORT, 持锁 5 逻辑拍) | T-SHORT-HOLDER | T-SHORT-HOLDER | — |

### 长持锁持有者

| 事务 | 条码 | 获得锁时刻 | 释放时刻 | 持锁时长 | 是否被阻塞 |
| --- | --- | --- | --- | --- | --- |
| T-CYC-A | BC-CYC-A | 46 | 未释放 | 22 | 是 |
| T-CYC-B | BC-CYC-B | 48 | 未释放 | 20 | 是 |
| T-CYC-C | BC-CYC-C | 50 | 未释放 | 18 | 是 |
| T-CHAIN-ROOT | BC-LK-ROOT | 55 | 未释放 | 13 | 否 |
| T-CHAIN-MID | BC-LK-MID | 57 | 未释放 | 11 | 是 |

### 裁决与依据

#### T-CHAIN-LEAF → 回滚整个事务

- 动作代码：`rollback_transaction`
- 最大等待：7 拍；阈值：6 拍；超时：是
- 优先级：P3（rank=3）；链上最大持锁：13 拍
- 受影响行：BC-LK-LEAF, BC-LK-MID
- 依据：低优先级事务 T-CHAIN-LEAF（P3，rank=3）等待 7 逻辑拍，已达到/超过超时阈值 6；上游链最长持锁 13 逻辑拍，存在长事务阻塞。回滚整个事务以释放 BC-LK-LEAF 并取消对 BC-LK-MID 的行锁等待（本事务持有：BC-LK-LEAF）。

#### T-CHAIN-MID → 中止当前写语句

- 动作代码：`abort_statement`
- 最大等待：10 拍；阈值：6 拍；超时：是
- 优先级：P2（rank=2）；链上最大持锁：13 拍
- 受影响行：BC-LK-MID, BC-LK-ROOT
- 依据：事务 T-CHAIN-MID（P2，rank=2）等待 10 逻辑拍，超过超时阈值 6；等待链上游最长持锁 13 逻辑拍。先中止针对 BC-LK-ROOT 的冲突写语句并安排重试；保留事务内其他已写内容与 BC-LK-MID 锁，避免直接回滚高/中优先级事务。

#### T-CYC-A → 继续等待

- 动作代码：`continue_wait`
- 最大等待：17 拍；阈值：6 拍；超时：是
- 优先级：P1（rank=1）；链上最大持锁：20 拍
- 受影响行：BC-CYC-A, BC-CYC-B, BC-CYC-C
- 依据：该事务位于等待环 CYCLE-01，环内已选定 T-CYC-B 为回滚受害者；本事务优先级 P1（rank=1），最大等待 17 逻辑拍（阈值 6）。协调裁决要求等待受害者回滚后沿链条释放锁，不对环内其他事务分别回滚，以避免级联中止。

#### T-CYC-B → 回滚整个事务

- 动作代码：`rollback_transaction`
- 最大等待：16 拍；阈值：6 拍；超时：是
- 优先级：P3（rank=3）；链上最大持锁：22 拍
- 受影响行：BC-CYC-A, BC-CYC-B, BC-CYC-C
- 依据：检测到等待环 CYCLE-01（链条 T-CYC-A → T-CYC-B → T-CYC-C → T-CYC-A）；按确定性受害者评分 `priority_rank×100 + 最长持锁×1` 选择最高分事务，T-CYC-B 得分为 320.0（优先级 rank=3，最长持锁 20 逻辑拍），为环内最高，因此选为受害者。其最大等待 16 逻辑拍，超时阈值 6 逻辑拍，回滚该事务可释放 BC-CYC-B，并取消对 BC-CYC-C 的等待，从而断开环 BC-CYC-A、BC-CYC-B、BC-CYC-C。

#### T-CYC-C → 继续等待

- 动作代码：`continue_wait`
- 最大等待：15 拍；阈值：6 拍；超时：是
- 优先级：P2（rank=2）；链上最大持锁：22 拍
- 受影响行：BC-CYC-A, BC-CYC-B, BC-CYC-C
- 依据：该事务位于等待环 CYCLE-01，环内已选定 T-CYC-B 为回滚受害者；本事务优先级 P2（rank=2），最大等待 15 逻辑拍（阈值 6）。协调裁决要求等待受害者回滚后沿链条释放锁，不对环内其他事务分别回滚，以避免级联中止。

#### T-SHORT-WAITER → 继续等待

- 动作代码：`continue_wait`
- 最大等待：2 拍；阈值：6 拍；超时：否
- 优先级：P2（rank=2）；链上最大持锁：5 拍
- 受影响行：BC-LK-SHORT, BC-LK-WAIT-OWN
- 依据：最大等待 2 逻辑拍，低于等待超时阈值 6 逻辑拍；等待链首个直接持有者为 T-SHORT-HOLDER，链上最大持锁时长 5 逻辑拍，未达到需要强制裁决的超时条件。

## 5. 提交序重放核对

| 读请求 | 快照 | 快照重放一致 | 全量基准差异数 | 首个差异位置 | 首个差异条码 |
| --- | --- | --- | --- | --- | --- |
| Q-SUMMARY-BEFORE | SV3 | 是 | 6 | 1 | BC-HO-001 |
| Q-SUMMARY-AFTER | SV4 | 是 | 7 | 1 | BC-HO-001 |
| Q-ROLLBACK-INSERT | SV4 | 是 | 7 | 1 | BC-HO-001 |
| Q-ROLLBACK-UPDATE | SV4 | 是 | 7 | 1 | BC-HO-001 |
| Q-RR-STALE-SV2 | SV2 | 是 | 6 | 1 | BC-HO-001 |
| Q-CURRENT-FINAL | SV7 | 是 | 0 | — | — |
| Q-LOCK-PEAK | SV7 | 是 | 0 | — | — |
| Q-LOCK-RECHECK | SV7 | 是 | 0 | — | — |

## 6. 验收检查

| 检查 ID | 检查项 | 结果 | 明细 |
| --- | --- | --- | --- |
| ACC-REPLAY-SNAPSHOT | 提交序前缀重放与快照可见行完全一致 | 通过 | 8/8 个读请求一致 |
| ACC-UNCOMMITTED | 未提交写入分类可定位到两次汇总前读 | 通过 | Q-SUMMARY-BEFORE/BC-HO-001=uncommitted_write |
| ACC-ROLLED-BACK-INSERT | 已回滚插入写入被正确分类 | 通过 | Q-ROLLBACK-INSERT/BC-HO-003=rolled_back_write |
| ACC-ROLLED-BACK-UPDATE | 已回滚更新写入被正确分类 | 通过 | Q-ROLLBACK-UPDATE/BC-HO-002=rolled_back_write |
| ACC-SNAPSHOT-OLD | 可重复读旧快照将新提交归为版本过旧 | 通过 | Q-RR-STALE-SV2/BC-HO-002=snapshot_too_old |
| ACC-DUPLICATE-ROOT | 两次汇总差异定位到 BC-HO-001 与 SV3→SV4 | 通过 | values=1→2, barcode=BC-HO-001, snapshots=SV3→SV4 |
| ACC-CYCLE-DETECT | 检测到 T-CYC-A/B/C 行锁等待环 | 通过 | cycles=['CYCLE-01:T-CYC-A->T-CYC-B->T-CYC-C->T-CYC-A'] |
| ACC-CYCLE-VICTIM | 环裁决选择低优先级 T-CYC-B 回滚 | 通过 | victim=T-CYC-B, decision=rollback_transaction |
| ACC-ACYC-CHAIN | 无环链输出 LEAF→MID→ROOT、直接/根持有者和持锁时长 | 通过 | T-CHAIN-LEAF → T-CHAIN-MID(BC-LK-MID, 持锁 11 逻辑拍) → T-CHAIN-ROOT(BC-LK-ROOT, 持锁 13 逻辑拍) |
| ACC-DECISIONS | 裁决覆盖继续等待、中止语句与回滚事务 | 通过 | T-CHAIN-LEAF=rollback_transaction, T-CHAIN-MID=abort_statement, T-CYC-A=continue_wait, T-CYC-B=rollback_transaction, T-CYC-C=continue_wait, T-SHORT-WAITER=continue_wait |
| ACC-FIRST-DIFF-POSITION | 提交序全量基准给出首个差异行位置 | 通过 | position=1, barcode=BC-HO-001 |
