# 天文台共享算力裁决内核

这是一个面向本地批处理的确定性裁决内核。它同时读取命名空间声明、逐逻辑时刻请求、借用/归还事件和在用工作负载清单，输出：

- 每个请求的最终去向、排队位次、等待时刻和拒绝/排队依据；
- 每个逻辑时刻的平台与命名空间 CPU/内存账目；
- 每笔借用的唯一结局（归还、回收、拒绝或零额度 no-op）；
- 受在用工作负载保护的到期回收顺序；
- 可直接用于验收审计的容量、配对、抢占、确定性和准入率指标。

实现只依赖 Python 标准库和 PyYAML，全程单进程运行。

## 快速运行

```bash
python3 main.py \
  --namespaces examples/namespaces.yaml \
  --requests examples/requests.jsonl \
  --events examples/events.jsonl \
  --workloads examples/workloads.jsonl \
  --output report.json \
  --check
```

等价的模块入口：

```bash
python3 -m observatory_arbiter \
  -n examples/namespaces.yaml \
  -r examples/requests.jsonl \
  -e examples/events.jsonl \
  -w examples/workloads.jsonl \
  -o report.json --strict
```

也支持位置参数：

```bash
python3 main.py NAMESPACES REQUESTS EVENTS WORKLOADS OUTPUT
```

如果请求、借用和归还混在一个 JSONL 中，可只传 `--events all.jsonl`；加载器会按 `type/kind/event` 分类，不会丢弃可识别事件。

`--check` 在指定 `--output` 时把紧凑审计结果写到 stdout；`--strict` 在任一验收项不通过时返回退出码 1。输入格式错误返回退出码 2。

## 输入格式

### 命名空间声明 YAML

最小声明：

```yaml
platform:
  cpu: 20
  memory: 40

namespaces:
  survey_a:
    base:  {cpu: 4, memory: 8}
    limit: {cpu: 10, memory: 20}
    reclaim_priority: 2
  survey_b:
    base:  {cpu: 4, memory: 8}
    limit: {cpu: 10, memory: 20}
    reclaim_priority: 1
```

可选的顶层字段：

- `units.cpu` / `units.memory`：仅作为账目单位标签；
- `day_length`：日均口径长度，默认 24；
- `max_wait`：排队上限，默认且最大为 30；
- `allow_pool_borrowing`：是否允许平台把空闲基础配额自动借给请求，默认 `false`。

常用字段别名也可用，例如 `base_quota`、`guaranteed`、`hard_limit`、`max_quota`，以及扁平的 `base_cpu`、`base_memory`、`max_cpu`、`max_memory`。所有资源量必须是非负整数（可带 `Ki/Mi/Gi` 后缀）。

### 请求 JSONL

```json
{"type":"request","request_id":"r1","namespace":"survey_a","time":0,"cpu":3,"memory":6,"duration":2,"peak":true}
```

关键字段：

- `request_id`：重复时按 `(逻辑时刻, request_id, 规范化内容)` 取第一条，其余标记 `duplicate_request_id`；
- `time`/`submit_time`：提交逻辑时刻；
- `cpu`、`memory`：整数资源量，也可放在 `resources`/`demand` 中；
- `duration`：占用时长，默认 1；
- `priority`：可选的队列优先级，数值越大越先尝试；
- `max_wait`：可选的单请求等待上限，实际生效值不超过 30；
- `peak`：可选的显式高峰标签。

### 借用与归还事件 JSONL

```json
{"type":"borrow","loan_id":"l1","lender":"survey_b","borrower":"survey_a","start_time":0,"expiry":6,"cpu":3,"memory":6,"reclaim_priority":2,"workload_ids":["w1"]}
{"type":"return","loan_id":"l1","time":4}
{"type":"workload_end","workload_id":"w1","time":2}
```

- `borrower` 为空：唯一结论为 `rejected / missing_borrower`；
- 借入额度为零：唯一结论为 `noop / zero_borrow`，不产生未配对台账；
- 借用方与出借方相同、未知命名空间、到期早于开始等情况均有固定拒绝原因；
- `loan_id` 重复时只接受排序后的第一条；
- `expiry` 可由 `ttl` 推导；缺省到期会在批次结束前结算；
- `workload_ids` 可由工作负载侧的 `loan_ids` 反向建立关联。

### 在用工作负载 JSONL

```json
{"type":"workload","workload_id":"w1","namespace":"survey_a","start_time":0,"remaining_runtime":7,"cpu":3,"memory":6,"loan_ids":["l1"]}
```

工作负载在 `[start_time, start_time + remaining_runtime)` 内占用资源。提供 `workload_end` 事件可表达提前结束；剩余运行时长变化会直接改变受保护借用的实际回收时刻和顺序。

## 裁决语义

### 确定性

所有事件先按逻辑时刻重排，再做稳定仲裁：

1. 释放已到期分配；
2. 处理工作负载结束与启动；
3. 处理归还；
4. 激活本时刻新借用；
5. 到期判定与受保护回收；
6. 服务既有队列；
7. 处理新请求；
8. 再次服务队列并生成时刻账本。

同一时刻的请求使用 `(submit_time, request_id, 规范化内容)` 排序，不依赖文件行号或提交先后。因此把同一批 JSONL 行任意打乱重放，准入结论、队列位次、借用结局和回收顺序保持一致。

### 四道准入闸门

请求按固定优先级检查四类约束，任一失败都给出唯一依据：

| `reason_code` | 含义 | 值班动作 |
| --- | --- | --- |
| `platform_capacity_insufficient` | 平台总剩余容量不足 | 推迟请求或等待其他项目释放 |
| `namespace_limit_exhausted` | 命名空间硬上限将越界 | 调整硬上限或改投其他项目 |
| `base_quota_exhausted` | 基础配额已用尽，且当前无可用借入额度 | 申请扩额或建立借用 |
| `borrow_limit_exhausted` | 当前借入额度已耗尽，但硬上限仍有空间 | 增加借入或等待借用归还 |

结构性不可行请求（例如单项请求已超过硬上限）立即拒绝；可能随后释放容量的请求进入确定性队列，最长等待 30 个逻辑时刻。超时拒绝保留 `reason_code=queue_timeout`，同时在 `reason_category` / `blocking_reason_code` 中保留最后一道真实阻塞依据。

`request.amount <= remaining` 使用闭区间判断；恰好等于剩余额度时准入。资源为 0 的请求有唯一准入 no-op 结论。

### 借用生命周期与保护

有效借用的唯一结局为：

- `returned`：到期前归还，或关联工作负载结束后自动归还；
- `reclaimed`：到期回收，或到期后受保护状态解除时回收；
- `rejected` / `noop`：未形成实际借出，不进入未配对统计。

到期回收排序键为：

```text
(borrower, 回收优先级降序, 到期时刻升序, loan_id)
```

其中更高数值优先级更紧急；文件名、JSONL 行号和提交顺序不参与排序。

回收前检查两层保护：

1. 借用显式关联的在用工作负载仍运行，则不回收；
2. 即使无显式关联，若移除该额度后剩余基础+借入额度不足以覆盖当前在用分配，也不回收。

回收只删除借用额度，不删除任何请求或工作负载分配。因此不会出现作业被抢占；受保护借用会在相关工作负载结束后按剩余运行时长自然解除保护，从而得到可随清单变化的回收顺序。

### 跨时刻账目

每笔实际借出都只有一个 `closed_at`、`close_reason` 和 `closed_by`，因此未配对条目为 0。

每个时刻的命名空间账本同时给出：

- `used`：实际在用 CPU/内存；
- `borrow_in` / `borrow_out`：当前有效借入/借出额度；
- `explicit_net_borrowed`：显式借用事件的净额；
- `net_borrowed`：按 `used - base` 得到的实际净借用位置；
- `pool_adjustment`：空闲基础配额与显式借用之间可复核的平台池调整量；
- `balance_delta`：实际净借用与 `used - base` 的差额，应为 0。

归还或回收后，借入/借出额度立即从账本移除，后续请求可以重新占用恢复的额度。

## 输出

完整 JSON 报告的主要键：

- `metrics` / `summary`：逐项验收指标；
- `performance`：端到端耗时、峰值 RSS 及对应耗时上限；
- `requests` / `request_decisions`：每笔请求的裁决、依据、位次和账目快照；
- `timeline`：逐逻辑时刻账目；
- `ledgers`：按时刻字符串索引的同一账本；
- `loans`：每笔借用的完整生命周期与保护事件；
- `reclaim_events` / `reclaim_order`：实际回收明细与顺序；
- `violations`、`warnings`：不可忽略的输入或运行诊断。

核心验收字段包括：

```text
out_of_bounds_time_count
unpaired_loan_entries
ledger_imbalance_entries
preempted_workloads
reclaimed_loans_with_running_users
reason_mismatch_count
conclusion_mismatch_count
expired_loan_reclaim_ratio
decided_ratio
peak_admission_rate
offpeak_admission_rate
peak_max_queue_wait
```

`ArbitrationResult.check()` 会把上述关键项汇总为 `{"ok": bool, "checks": ...}`。

## Python API

```python
from observatory_arbiter import arbitrate_files

result = arbitrate_files(
    "namespaces.yaml",
    "requests.jsonl",
    "events.jsonl",
    "workloads.jsonl",
)
print(result.metrics["peak_admission_rate"])
print(result.check())
result.write("report.json")
```

也可以直接构造 `Request`、`Loan`、`Workload` 和 `RecordEvent`，调用：

```python
from observatory_arbiter import Arbiter

result = Arbiter(platform_spec).run(requests, loans, events, workloads)
```

每次 `run` 都会复制输入生命周期对象，同一批对象可以安全重复运行。

## 测试与压测

```bash
pytest -q
python3 scripts/benchmark.py --requests 20000
# 强排队/性能压力
python3 scripts/benchmark.py --requests 20000 --arrivals-per-tick 20
```

测试覆盖：乱序重放一致性、四类拒绝依据、闭区间额度边界、重复请求 ID、空借用方、零额度借用、早结束、晚归还、借用保护、剩余运行时长改变回收顺序、峰值/低峰准入和 CLI 审计。
