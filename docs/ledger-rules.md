# 账务与重放规则

## 1. 基础状态

事件按 `(at, 输入数组下标)` 稳定排序。同一逻辑时刻不会按字典键或租户名重排。每个事件解析后固定所属周期，周期状态之间完全隔离。

设备组上报量：

```text
units = messages * unit.units_per_message
```

`messages` 与 `units_per_message` 都是非负/正整数，因此折算没有浮点数、舍入或跨周期进位。

周期状态包括：

- `reported_units`：全部上报折算量；
- `admitted_usage_units`：已经占用额度的部分；
- `suppressed_units`：被超额抑制的部分；
- `borrowed_in_outstanding`：借入未回收余额；
- `lend_out_outstanding`：借出未回收余额；
- `channel_stats`：按设备组统计的通道用量；
- 抑制状态和恢复依据。

始终满足：

```text
reported_units = admitted_usage_units + suppressed_units
```

## 2. 上报计费

处理一条上报事件时：

```text
credit_cap = max(0, base_quota + borrowed_in - lend_out)
allowance = max(0, credit_cap - admitted_usage)
admitted = min(units, allowance)
suppressed_delta = units - admitted
```

只有 `admitted` 计入租户用量和通道容量。`suppressed_delta` 进入抑制台账，并按新增差额记录一次扣减。

通道容量核对使用 `admitted_units`，原始上报量仍保留在 `reported_units` 中用于审计。

## 3. 可借出与可借入

```text
usage_idle = base_quota - admitted_usage
guarantee_cap = usage_idle - guarantee_min
after_lent_cap = guarantee_cap - lend_out_outstanding
lendable_upper = max(0, after_lent_cap)
```

不使用借入额度再次转借，因此可借出上界只基于本租户基础额度和担保约束。

借入侧：

```text
borrowable_remaining =
  max(0, borrow_limit - borrowed_in_outstanding)
```

授予同时要求申请金额不超过 `lendable_upper` 和 `borrowable_remaining`。

`binding_constraint`：

| 值 | 条件 |
| --- | --- |
| `usage_idle` | `base_quota - admitted_usage <= 0` |
| `guarantee_min` | 空闲量仍为正，但扣担保后 `<= 0` |
| `unrecovered_lent` | 扣担保后仍为正，但再扣未回收借出后 `<= 0` |
| `none` | 尚有正的可借出量 |

## 4. 授予与归还

授予时同时增加：

```text
lender.lend_out_outstanding += amount
borrower.borrowed_in_outstanding += amount
```

主动归还按事件金额减少两侧余额。归还金额超过剩余额度视为输入错误，不进行静默截断。

借期必须满足：

```text
cycle.start_at <= start_at < end_at <= cycle.end_at
end_at - start_at <= max_lease
```

申请时已不满足条件的只输出拒绝记录，不创建贷款。

## 5. 回收

候选贷款为同一周期、同一借出方、仍 active 的贷款。排序键：

```text
(end_at <= recovery_at 的已到期优先,
 priority 升序,
 end_at 升序,
 贷款建立顺序)
```

触发方式：

- 周期到 `end_at` 时自动结算：逐借出方回收全部剩余额度；
- 担保租户突发上报导致可用额度低于 `guarantee_min`：只回收差额；
- 显式 `recovery` 事件：按给定金额或担保差额回收；
- 显式 `settle` 事件：按周期结算语义回收。

回收一笔后同时减少：

```text
loan.remaining
lender.lend_out_outstanding
borrower.borrowed_in_outstanding
```

部分回收不修改 `loan.end_at` 和 `loan.guarantee_return`。回收记录保存回收前后的余额、剩余借期终点、担保归还量、是否到期、是否结算及回收 ID。

借出方在回收后仍低于担保下限时，内核将借出方自身超过担保下限允许额度的计费用量转入抑制，确保 `available >= guarantee_min`。若基础额度本身低于担保下限，报告会通过 `first_guarantee_violation` 明确暴露该不可满足输入。

## 6. 抑制

当借入额度被回收时：

```text
new_credit = max(0, base_quota + borrowed_in - lend_out)
if admitted_usage > new_credit:
    suppressed_delta = admitted_usage - new_credit
    admitted_usage = new_credit
```

抑制只记录新增差值。状态已经 active 时不会为同一差值再次生成激活事件。`suppression_deductions` 中同一周期所有 `deducted_units` 之和等于该租户最终 `suppressed_units`。

若超额来自借用额度被回收，此前的通道累计也会同步回拨：按上报事件的后进先出顺序，把对应设备组的 `admitted_units` 减去并加到 `suppressed_units`。因此账户计费用量始终等于该租户关联设备组的通道计费量之和。

恢复条件：

- 新周期重置；
- 主动归还全部借入额度且归还后的容量调整没有产生新超额时，记录 `borrowed_quota_returned`；
- 输入显式结算后，已抑制量不会自动重新计入，除非进入新周期。

## 7. 守恒

每个租户逐周期：

```text
visible_supply =
  base_quota + borrowed_in_outstanding - lend_out_outstanding

used_plus_available =
  admitted_usage + available_quota

delta = visible_supply - used_plus_available
```

`delta` 必须为 0。

额度细分为：

```text
available_quota = guarantee_held + free_after_guarantee
guarantee_held = min(guarantee_min, max(0, available_quota))
```

周期总计中，借入和借出应相互抵消：

```text
sum(borrowed_in_outstanding) - sum(lend_out_outstanding) = 0
```

因此平台可见额度总量：

```text
sum(base_quota) = sum(admitted_usage) + sum(available_quota)
```

在借出方和借入方两侧都未结算完成时，前一条逐租户公式仍成立；周期结算后两侧余额同时归零，总量公式也成立。

## 8. 增量失效范围

借用图节点为租户，边来自每一条 `borrow_apply`，包括最终被拒绝的申请，因为调整借用上限或担保下限可能改变拒绝结果。

被调整租户所在连通分量即重算范围。局部输入保留：

- 范围内租户；
- 范围内租户的设备组；
- 范围内设备组的上报；
- 双方均在范围内的借用申请；
- 范围内贷款的归还；
- 范围内借出方的回收；
- 全局或范围内的结算事件。

局部结果只包含该分量。全量结果按同一分量过滤后，以下类别逐记录比较：

- 用量账目和通道用量；
- 租户周期账户；
- 授予、拒绝、归还、贷款状态；
- 回收与担保核对；
- 抑制、抑制事件和抑制扣减；
- 最终可借出上界及历史快照。

比较发现差异时，输出类别、记录下标、租户和事件序号，便于定位首个不一致点。

## 9. 确定性

确定性来自：

- 固定输入顺序和稳定排序；
- 固定种子整数伪随机生成器；
- 纯整数运算；
- 固定的贷款、归还、回收 ID 生成规则；
- 不带时间戳的 JSON；
- `sort_keys=True`、固定缩进和固定换行。

因此相同输入、相同内核版本在本地重复运行会得到逐字节一致的 `result.json` 及其他拆分文件。
