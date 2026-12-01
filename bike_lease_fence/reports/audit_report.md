# 独立核算与令牌单调性核对报告

## 1. 核对方法

审计模块 `bike_fence.audit` 不调用引擎代码，仅读取种子生成的 `ScenarioBundle`（声明 + 事件流 JSON/SQLite 原始事件），用独立的过程式时间线重新推进每终端租约状态机、重新发放令牌（GRANT/RENEW/BARRIER/FREEZE）、复算逐请求栅栏裁决与版本化归属，再与 SQLite 中引擎持久化的 `token_ledger`、`adjudication`、`ownership_version`、`handover`、`vehicle_state_history` 逐行比对。

## 2. 比对总览

| 核对项 | 结果 |
| --- | --- |
| audit_status | PASS |
| seed | 20261202 |
| requests_checked | 40 |
| ledger_rows_expected | 43 |
| ledger_match | True |
| adjudication_requests_checked | 40 |
| token_issuance_deviations | 0 |
| fence_adjudication_deviations | 0 |
| versions_match | True |
| handovers_match | True |
| counts_match | True |
| monotonicity_pass | True |
| finding_count | 0 |

**总体结论：PASS — 持久化产物与独立真值完全一致**

## 3. 偏差清单（按站点/请求标注来源）

无偏差：令牌发放、栅栏裁决、归属版本、移交记录与车辆数在全部站点、全部请求上均与独立核算一致。

## 4. 逐站点逐请求核对表

| 请求# | 站点 | 终端 | 携带令牌 | 独立复算裁决 | 持久化裁决 | 复算当前令牌 | 持久化当前令牌 | 偏差来源 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 4 | S01 | T01-B | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 5 | S01 | T01-A | 1 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 6 | S01 | T01-A | 1 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 8 | S01 | T01-C | 6 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 6 | 6 | 一致 |
| 9 | S01 | T01-B | 4 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 6 | 6 | 一致 |
| 10 | S01 | T01-B | 4 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 6 | 6 | 一致 |
| 11 | S01 | T01-C | 6 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 6 | 6 | 一致 |
| 21 | S02 | T02-NEW | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 22 | S02 | T02-OLD | 2 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 23 | S02 | T02-OLD | 2 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 24 | S02 | T02-OLD | 2 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 26 | S02 | T02-OLD | 6 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 6 | 6 | 一致 |
| 27 | S02 | T02-OLD | 6 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 6 | 6 | 一致 |
| 28 | S02 | T02-NEW | 4 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 6 | 6 | 一致 |
| 30 | S03 | T03-M | 1 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 1 | 1 | 一致 |
| 33 | S03 | T03-N | 3 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 3 | 3 | 一致 |
| 34 | S03 | T03-M | 1 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 3 | 3 | 一致 |
| 35 | S03 | T03-M | 1 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 3 | 3 | 一致 |
| 37 | S03 | T03-N | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 40 | S03 | T03-M | 1 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 42 | S03 | T03-M | 6 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 6 | 6 | 一致 |
| 43 | S03 | T03-N | 4 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 6 | 6 | 一致 |
| 48 | S04 | T04-Y | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 49 | S04 | T04-X | 2 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 50 | S04 | T04-Y | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 51 | S04 | T04-X | 1 | REJECT/NO_OWNER | REJECT/NO_OWNER | 无主 | 无主 | 一致 |
| 56 | S05 | T05-P | 3 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 3 | 3 | 一致 |
| 59 | S05 | T05-P | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 62 | S05 | T05-Q | 7 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 7 | 7 | 一致 |
| 63 | S05 | T05-P | 4 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 7 | 7 | 一致 |
| 64 | S05 | T05-Q | 7 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 7 | 7 | 一致 |
| 65 | S05 | T05-P | 3 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 7 | 7 | 一致 |
| 68 | S06 | T06-R1 | 2 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 2 | 2 | 一致 |
| 70 | S06 | T06-R1 | 2 | REJECT/NO_OWNER | REJECT/NO_OWNER | 无主 | 无主 | 一致 |
| 72 | S06 | T06-R2 | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 73 | S06 | T06-R2 | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 74 | S06 | T06-R1 | 2 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 4 | 4 | 一致 |
| 76 | S06 | T06-R2 | 4 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 4 | 4 | 一致 |
| 78 | S06 | T06-R2 | 5 | ALLOW/FENCE_OK | ALLOW/FENCE_OK | 5 | 5 | 一致 |
| 79 | S06 | T06-R1 | 2 | REJECT/STALE_TOKEN | REJECT/STALE_TOKEN | 5 | 5 | 一致 |

## 5. 令牌单调性核对

### S01

- 发放序列（GRANT/RENEW）：`1 → 3 → 4 → 6`；严格递增：是 ✅。
- 持久化序列：`1 → 3 → 4 → 6`；严格递增：是 ✅。
| BARRIER 令牌 | 移交前最大发放值 | 等于最大发放+1 |
| --- | --- | --- |
| 2 | 1 | 成立 ✅ |
| 5 | 4 | 成立 ✅ |

### S02

- 发放序列（GRANT/RENEW）：`1 → 2 → 4 → 6`；严格递增：是 ✅。
- 持久化序列：`1 → 2 → 4 → 6`；严格递增：是 ✅。
| BARRIER 令牌 | 移交前最大发放值 | 等于最大发放+1 |
| --- | --- | --- |
| 3 | 2 | 成立 ✅ |
| 5 | 4 | 成立 ✅ |

### S03

- 发放序列（GRANT/RENEW）：`1 → 3 → 4 → 6`；严格递增：是 ✅。
- 持久化序列：`1 → 3 → 4 → 6`；严格递增：是 ✅。
| BARRIER 令牌 | 移交前最大发放值 | 等于最大发放+1 |
| --- | --- | --- |
| 2 | 1 | 成立 ✅ |
| 5 | 4 | 成立 ✅ |

### S04

- 发放序列（GRANT/RENEW）：`1 → 2 → 4`；严格递增：是 ✅。
- 持久化序列：`1 → 2 → 4`；严格递增：是 ✅。
| BARRIER 令牌 | 移交前最大发放值 | 等于最大发放+1 |
| --- | --- | --- |
| 3 | 2 | 成立 ✅ |

### S05

- 发放序列（GRANT/RENEW）：`1 → 2 → 3 → 4 → 6 → 7`；严格递增：是 ✅。
- 持久化序列：`1 → 2 → 3 → 4 → 6 → 7`；严格递增：是 ✅。
| BARRIER 令牌 | 移交前最大发放值 | 等于最大发放+1 |
| --- | --- | --- |
| 5 | 4 | 成立 ✅ |

### S06

- 发放序列（GRANT/RENEW）：`1 → 2 → 4 → 5`；严格递增：是 ✅。
- 持久化序列：`1 → 2 → 4 → 5`；严格递增：是 ✅。
| BARRIER 令牌 | 移交前最大发放值 | 等于最大发放+1 |
| --- | --- | --- |
| 3 | 2 | 成立 ✅ |

逐持有者令牌序列核对（含同一终端连续续约与移交后新主首令牌）：

| 站点 | 终端 | 令牌序列 | 结论 |
| --- | --- | --- | --- |
| S01 | T01-A | 1 | 严格递增 ✅ |
| S01 | T01-B | 3 → 4 | 严格递增 ✅ |
| S01 | T01-C | 6 | 严格递增 ✅ |
| S02 | T02-NEW | 4 | 严格递增 ✅ |
| S02 | T02-OLD | 1 → 2 → 6 | 严格递增 ✅ |
| S03 | T03-M | 1 → 6 | 严格递增 ✅ |
| S03 | T03-N | 3 → 4 | 严格递增 ✅ |
| S04 | T04-X | 1 → 2 | 严格递增 ✅ |
| S04 | T04-Y | 4 | 严格递增 ✅ |
| S05 | T05-P | 1 → 2 → 3 → 4 | 严格递增 ✅ |
| S05 | T05-Q | 6 → 7 | 严格递增 ✅ |
| S06 | T06-R1 | 1 → 2 | 严格递增 ✅ |
| S06 | T06-R2 | 4 → 5 | 严格递增 ✅ |

## 6. 验收对照

- 令牌发放真值逐请求核对：40 个请求全部通过 `携带令牌 >= 当前主属令牌` 规则（无主窗口按 NO_OWNER 拒绝），放行/拒绝与独立复算完全一致。
- 轨迹与归属表比对：台账 43 行、归属版本 17 个、移交 9 次、车辆数历史 31 条全部一致。
- 核心争议：S02 旧主迟写请求 #22 携带令牌 2 被当前令牌 4 栅栏拒绝，站点车辆数保持新主锚点值 12；首个越界请求 #26（令牌 6=当前 6）放行。
- 单调性结论：所有站点发放序列、所有终端持有序列严格递增；9 次移交的 BARRIER 均满足“不小于当前最大发放值加一”。
