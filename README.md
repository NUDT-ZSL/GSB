# 工业遥测配额核验内核

这是一个只依赖 Python 标准库的确定性重放工程，用于核验多租户设备组的周期遥测配额、额度借用、担保回收、超额抑制与账目守恒。

工程包含：

- 固定种子事件生成器；
- 逐事件稳定重放的配额核验内核；
- 借用、部分回收、结算和抑制的完整审计记录；
- 基于借用关系连通分量的局部增量重算；
- 增量结果与全量重放的逐记录比对；
- 可直接比较的解析真值 JSON；
- 命令行入口、JSON 文件接口和标准库单元测试。

## 快速开始

环境要求：Python 3.10+，不需要安装任何第三方包。

```bash
cd "$(git rev-parse --show-toplevel)"

# 生成固定种子输入、真值，执行重放、真值校验和局部调整核验
python3 -m quota_kernel demo

# 运行全部单元测试
python3 -m unittest discover -s tests -v
```

`demo` 输出类似：

```json
{
  "affected_tenants": ["tenant-a", "tenant-b", "tenant-c"],
  "balanced": true,
  "incremental_consistent": true,
  "verify_consistent": true
}
```

## 固定路径

| 路径 | 内容 |
| --- | --- |
| `data/generated/input.json` | 固定种子生成的事件输入 |
| `data/generated/truth.json` | 输入哈希、解析真值与完整预期重放结果 |
| `data/generated/replay/result.json` | 完整重放结果 |
| `data/generated/replay/*.json` | 用量、通道、账户、借用、回收、抑制、守恒等拆分结果 |
| `data/generated/verification.json` | 真值逐 JSON 字段比对报告 |
| `data/generated/adjustment.json` | 局部调整后的增量结果与全量比对报告 |

所有 JSON 文件使用 UTF-8、2 空格缩进、排序键和末尾换行写出。重放过程不包含当前时间、随机 UUID 或绝对路径，因此同一输入重复运行会生成逐字节一致的结果文件。

## 常用命令

```bash
# 重新生成固定种子样本和真值
python3 -m quota_kernel generate \
  --seed 20261129 \
  --out data/generated/input.json \
  --truth data/generated/truth.json

# 重放并输出全部 JSON
python3 -m quota_kernel replay \
  --input data/generated/input.json \
  --out-dir data/generated/replay

# 与真值比较
python3 -m quota_kernel verify \
  --input data/generated/input.json \
  --truth data/generated/truth.json \
  --out data/generated/verification.json

# 修改借用上限或担保下限，只重算关联分量
python3 -m quota_kernel adjust \
  --input data/generated/input.json \
  --change tenant-b:borrow_limit=300 \
  --out data/generated/adjustment.json

# 可重复传入多个 --change
python3 -m quota_kernel adjust \
  --input data/generated/input.json \
  --change tenant-b:borrow_limit=300 \
  --change tenant-a:guarantee_min=250 \
  --out /tmp/adjustment.json
```

`adjust` 只接受 `borrow_limit` 和 `guarantee_min` 两个可调字段。退出码为 `0` 表示增量与全量一致，`1` 表示比对发现不一致，`2` 表示输入或文件错误。

也可以在 Python 中直接使用 JSON 文件接口：

```python
from quota_kernel.engine import ReplayEngine
from quota_kernel.jsonio import read_json, write_json
from quota_kernel.model import load_scenario

scenario = load_scenario(read_json("data/generated/input.json"))
result = ReplayEngine(scenario).run()
write_json("data/generated/replay/result.json", result)
```

## 输入结构

顶层输入为 JSON 对象，`schema_version` 固定为 `1`：

```json
{
  "schema_version": 1,
  "scenario_id": "example",
  "max_lease": 350,
  "cycles": [
    {"cycle_id": "C1", "start_at": 0, "end_at": 1000}
  ],
  "tenants": [
    {
      "tenant_id": "tenant-a",
      "base_quota": 1000,
      "borrow_limit": 120,
      "guarantee_min": 200
    }
  ],
  "device_groups": [
    {
      "group_id": "group-a-1",
      "tenant_id": "tenant-a",
      "channel_id": "channel-a-1",
      "channel_capacity": 900,
      "unit": {"name": "decau", "units_per_message": 2}
    }
  ],
  "events": [
    {
      "seq": 1,
      "at": 10,
      "type": "report",
      "cycle_id": "C1",
      "group_id": "group-a-1",
      "messages": 30
    }
  ]
}
```

事件类型：

| `type` | 关键字段 |
| --- | --- |
| `report` | `group_id`, `messages` |
| `borrow_apply` | `lender_id`, `borrower_id`, `amount`, `start_at`, `end_at`, `priority`, `guarantee_return`, 可选 `loan_id` |
| `borrow_return` | `loan_id`, 可选 `amount`，缺省表示归还全部剩余额度 |
| `recovery` | `lender_id`, `reason`, 可选 `amount` |
| `settle` | 可选 `tenant_id`；需要在周期结束时刻触发 |

所有额度、容量和逻辑时刻均为整数。周期采用左闭右开区间 `[start_at, end_at)`。若未显式提供 `cycle_id`，普通事件按 `at` 自动归入唯一周期；结算事件必须位于对应周期结束时刻。

周期到达 `end_at` 时，内核会在同一时刻的输入事件之前自动执行一次周期结算。输入事件本身仍严格按 `(at, 输入数组顺序)` 稳定处理。

## 核心账务规则

对每个 `(tenant_id, cycle_id)`：

```text
可用额度 = 基础额度 + 借入未回收量 - 借出未回收量 - 计费用量
可借出上界 = max(0, 基础额度 - 计费用量 - 担保下限 - 借出未回收量)
可借入余量 = max(0, 借用上限 - 借入未回收量)
```

`lendable_upper` 同时输出未截断的：

- `usage_idle_units = 基础额度 - 计费用量`；
- `guarantee_reserved_cap_units = usage_idle_units - 担保下限`；
- `after_unrecovered_lent_units = guarantee_reserved_cap_units - 借出未回收量`；
- `borrow_limit_units` 与 `borrowable_remaining_units`。

`binding_constraint` 在额度归零时指出是 `usage_idle`、`guarantee_min` 还是 `unrecovered_lent` 触界；`limiting_factor` 指出当前始终起压缩作用的项。

借用申请按以下顺序拒绝，绝不截断后授予：

1. 借出方与借入方相同；
2. 借期超过 `max_lease`；
3. 借用区间跨周期；
4. 金额超过借入方剩余借用上限；
5. 金额超过借出方可借出上界。

回收顺序为：已到期借用优先，再按 `priority` 升序、`end_at` 升序、贷款建立顺序。周期结算回收全部剩余额度；担保租户突发上报只回收恢复担保下限所需的差额。

回收后若某笔借用仍有剩余，保留原 `end_at` 和 `guarantee_return`，不会重写借期或担保归还量。

## 抑制语义

内核区分：

- `reported_units`：全部上报折算量；
- `admitted_usage_units`：实际占用配额与通道容量的量；
- `suppressed_units`：超过可用额度、不得再占用共享配额和通道容量的量。

借入额度被回收或结算后，若计费用量超过新额度，超出部分移入 `suppressed_units`。抑制扣减按差额记录，同一周期不会对同一批超额重复扣减。新周期会重置抑制状态，并输出 `new_cycle_reset` 恢复依据。

## 守恒关系

每个周期、每个租户核对：

```text
基础额度 + 借入未回收量 - 借出未回收量
  = 计费用量 + 可用额度
```

并进一步核对：

```text
可用额度 = 担保保留量 + 担保外自由额度
```

周期总计还输出：

- `visible_supply_units`；
- `admitted_usage_units`；
- `available_quota_units`；
- `loan_transfer_net_units`；
- `delta_units`；
- `first_unbalanced_tenant`；
- `first_guarantee_violation`。

抑制量不参与占用侧守恒，因为它不占用通道容量。

## 增量重算

`adjust` 先把所有 `borrow_apply` 的借出方和借入方连成无向图，再取被调整租户所在连通分量作为重算范围。随后：

1. 仅保留该分量的租户、设备组和相关事件；
2. 在局部输入上重新执行完整内核；
3. 将局部账目、授予、拒绝、归还、回收、抑制和可借出快照与全量调整结果按范围过滤后逐记录比较；
4. 输出 `consistent`、已匹配类别和首个差异的 `tenant_id` / `event_seq`。

样例中调整 `tenant-b` 只影响 `tenant-a/b/c`，孤立租户 `tenant-d` 不会被重算。

## 输出文件说明

| 文件 | 内容 |
| --- | --- |
| `usage_ledger.json` | 逐租户逐周期消息数、折算量、计费用量与抑制量 |
| `channel_usage.json` | 逐设备组/通道的容量、折算、计费和溢出 |
| `accounts.json` | 逐租户逐周期综合额度账目与最终抑制状态 |
| `lendable_upper.json` | 最终可借出上界、逐项扣减依据和可借入余量 |
| `lendable_history.json` | 关键事件后的可借出快照 |
| `loans.json` | 全部借用笔次、剩余额度、剩余状态与交易引用 |
| `borrow_grants.json` | 授予记录 |
| `borrow_rejections.json` | 拒绝记录与原因码 |
| `loan_returns.json` | 主动归还记录 |
| `recoveries.json` | 回收笔次、是否到期、是否结算、部分回收后的借期/担保 |
| `guarantee_checks.json` | 回收后的担保额度核对 |
| `suppression.json` | 逐租户逐周期最终抑制判定 |
| `suppression_events.json` | 抑制生效、解除和新周期重置 |
| `suppression_deductions.json` | 每次抑制扣减明细 |
| `conservation.json` | 逐周期守恒报告和首个不平衡租户 |
| `result.json` | 上述全部结果的合并文件 |

## 项目结构

```text
quota_kernel/
  model.py         输入解析与校验
  engine.py        确定性配额重放内核
  generator.py     固定种子样本与真值生成
  incremental.py   局部失效增量重算与全量比对
  comparison.py    首差异定位
  jsonio.py        确定性 JSON 读写
  cli.py           命令行入口
tests/
  test_quota_kernel.py
data/generated/    固定路径样本、真值和重放产物
```

更详细的算法约定见 `docs/ledger-rules.md`。
