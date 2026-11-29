# 场馆票务边缘代理离线预演器

这是一个只使用 Python 3 标准库的确定性仿真工程。它从固定 seed 生成闸机、入口、核验实例、请求到达、实例时延采样和瞬断事件，然后推进边缘反向代理的连接池与后端转发，输出逐请求证据、扫码核验超时归因、增量/全量逐请求对照和按入口、请求类型汇总的账目。

## 快速运行

```bash
python3 ticket_proxy.py --seed 20261130
```

常用参数：

```bash
python3 ticket_proxy.py \
  --seed 20261130 \
  --max-idle-connections 3 \
  --max-concurrent-per-connection 2 \
  --idle-timeout 1.5 \
  --verify-deadline 3.0 \
  --reroute-penalty 0.75 \
  --output result.json
```

显式预演参数调整：

```bash
python3 ticket_proxy.py --seed 20261130 \
  --change-at 2.0 \
  --change-idle-timeout 0.25 \
  --change-max-concurrent-per-connection 3 \
  --change-instance-health verify-01=down
```

其他入口：

```bash
python3 -m ticket_proxy_sim --seed 20261130
./ticket_proxy.py --seed 20261130 --compact
python3 -m unittest discover -v
```

`--dump-project project.json` 可导出本次使用的独立工程真值；`--project project.json` 可重新装载并推进该工程。装载外部工程时，也可以继续用初始连接池参数覆盖其 `reuse_policy`。

未指定任何 `--change-*` 时，CLI 默认在最大到达时刻的 35% 处把空闲超时缩短一半，以演示增量重算；`--no-incremental` 可关闭该默认变更。所有结果仍然是同一份报告中的基线、增量和全量重算三部分。

## 工程格式

```json
{
  "schema_version": 1,
  "seed": 20261130,
  "entrances": [
    {"id": "entrance-01", "name": "入口 1", "gate_ids": ["gate-01-01"]}
  ],
  "gates": [
    {
      "id": "gate-01-01",
      "entrance_id": "entrance-01",
      "instance_id": "verify-01"
    }
  ],
  "instances": [
    {"id": "verify-01", "name": "核验实例 1", "weight": 5, "healthy": true}
  ],
  "reuse_policy": {
    "max_idle_connections": 3,
    "max_concurrent_per_connection": 2,
    "idle_timeout_seconds": 1.5,
    "verify_deadline_seconds": 3.0,
    "reroute_penalty_seconds": 0.75
  },
  "requests": [
    {
      "id": "req-0001",
      "arrival_time": 0.35,
      "arrival_order": 0,
      "entrance_id": "entrance-01",
      "gate_id": "gate-01-01",
      "type": "scan",
      "instance_delay_samples": {
        "verify-01": 0.42
      }
    }
  ],
  "outage_events": [
    {
      "id": "outage-001",
      "instance_id": "verify-01",
      "start_time": 4.2,
      "end_time": 4.8,
      "reason": "transient_disconnect"
    }
  ]
}
```

请求类型固定为：

- `scan`：扫码核验，优先级 3。
- `reentry`：重复入场复核，优先级 2。
- `refund`：退票查询，优先级 1。

`instance_delay_samples` 是对每个已声明实例的独立处理时延采样，转投后使用新实例的采样值。加载时会校验入口与闸机双向挂接、实例引用、权重、请求引用、瞬断引用、时延采样和全部复用参数。

闸机的 `instance_id` 用于声明式上游引用完整性校验；实际请求转发按健康实例权重表在全部健康实例中做确定性加权选择。

## 装载错误

只要发现任一装载错误，命令返回码为 `2`，报告中的 `load_validation.valid` 为 `false`。每个错误都包含：

```json
{
  "code": "UNKNOWN_INSTANCE",
  "entry_id": "entrance-01",
  "field_path": "gates[0].instance_id",
  "message": "闸机 'gate-01-01' 引用了未声明核验实例 'missing'",
  "source": "<generated>"
}
```

入口级错误使用入口 id；代理全局错误使用首个入口 id 或 `*`。即使工程非法，输入 `requests` 数组中的每条请求仍会在 `baseline.per_request` 中生成一条 `status: "rejected"` 记录，不会静默消失。

## 推进语义

### 逻辑时间与同刻顺序

时间在内部统一转换为微秒整数，不使用浮点时钟。对同一逻辑时刻按以下顺序处理：

1. 处理此前已确定完成时刻的请求，释放连接并发位。
2. 处理该时刻开始的实例瞬断，转投已经分配实例但尚未开始处理的请求。
3. 启动连接并发等待队列，并在出现容量时发出池等待批次。
4. 接收该时刻到达的请求，按 `scan > reentry > refund`、再按 `arrival_order`、最后按请求 id 稳定排序。
5. 回收超时空闲连接。

因此，同一时刻的到达请求不会看到尚未确定的新连接状态；完成事件在到达前生效，但其完成时刻在此前已被唯一确定。

### 连接归属

`max_idle_connections` 是本题连接池的有限连接上限。每条连接最多同时承载 `max_concurrent_per_connection` 条已进入处理的请求。

对一条请求：

1. 优先复用并发位未满的现有连接；选择活跃数最少、最后分配最早、连接 id 最小的连接。
2. 没有可复用并发位且连接数未达上限时新建连接。
3. 否则进入池等待队列。

连接上的复用次数定义为该连接被第二条及后续请求使用的累计次数。新建连接上的第一条请求为 `0`，第二条为 `1`，依此类推。

空闲连接在活跃数归零后经过 `idle_timeout_seconds` 回收。`0` 表示连接一旦空闲，在后续逻辑时刻即可回收。

### 等待分解

等待时间严格拆成两个相加分量：

- `pool_wait_seconds`：到达后到该请求所在批次获得连接池容量为止。
- `connection_wait_seconds`：获得池容量并分配到具体连接后，到同连接并发位真正可用为止。

`total_wait_seconds = pool_wait_seconds + connection_wait_seconds`。前者对应连接池满，后者对应同一连接并发占位。

`active_requests_on_connection` 是该请求获得连接并发位后的快照值；连接的最终累计值仍可在 `connections[].reuse_count` 中复核。

### 实例选择与瞬断

初始实例在请求到达时，从当时健康且权重大于 0 的实例中按权重确定性选择。选择使用基于 `seed + request_id + 选择时刻 + 用途 + 已排除实例` 的 SHA-256 抽签，不依赖进程随机状态。

瞬断事件在 `[start_time, end_time)` 内使实例不健康。若请求已选好实例但尚未开始处理，瞬断发生时立即：

- 从当时其他健康实例中重新加权选择。
- 记录被放弃实例、新实例、原因、发生时刻和额外时延。
- 每次成功转投增加 `reroute_penalty_seconds`。

若当时没有其他健康实例，请求标记为 `status: "unreachable"`，不产生处理完成，也不计入 `completed_count`。
不可达请求的 `delay_breakdown_seconds` 只统计到失败时刻，不把尚未实际执行的计划处理/转投附加延迟计入；每次转投的 `extra_delay_seconds` 仍完整保留在 `reroutes[]` 中作为证据。

`--change-instance-health INSTANCE=up` 也会在变更时刻恢复初始 `healthy: false` 的实例；恢复后仍会继续受之后发生的瞬断窗口约束。

### 时限与归因

只有 `scan` 请求参与扫码核验时限判定。完成请求的总时延为：

```text
total_latency =
  pool_wait + connection_wait + instance_processing + outage_reroute
```

超过 `verify_deadline_seconds` 即 `timed_out: true`。不可达的扫码请求也视为无法满足时限，此时 `timeout_attribution` 为额外的 `instance_unreachable`，并单独出现在 `unreachable_requests` 中。

已完成但超时的扫码请求，在以下四个分量中取最大值作为唯一归因：

- `connection_pool_full`
- `connection_concurrency`
- `instance_processing`
- `outage_reroute`

完全并列时按 `outage_reroute > instance_processing > connection_pool_full > connection_concurrency` 固定顺序裁决，保证唯一。逐请求的完整分量仍保留在 `delay_breakdown_seconds`。

## 增量与全量对照

参数或实例健康状态通过 `--change-at` 在指定逻辑时刻生效。如果显式变更但未给 `--change-at`，缺省为 `0`。

增量引擎保留变更时刻之前已经结束的请求结果，包括其连接归属、复用次数、时延分解和实例归属，并从边界时刻仍在活动的连接、等待队列、活动请求和完成事件现场续跑，而不是截取全量结果后缀。随后独立运行一次全量重算，并逐请求比较以下关键字段：

- 连接归属、复用命中与累计复用次数。
- 池等待、连接并发等待与总等待。
- 初始/最终实例、转投记录及额外时延。
- 开始/完成/总时延、超时判定与唯一归因。

`comparison.per_request` 对每条请求都给出一致性结论，而不是只给整体摘要。完全一致时 `comparison.consistent` 为 `true`，`first_mismatch` 为 `null`；不一致时报告首个不一致请求 id 及字段级增量和全量值。

## 输出结构

主要字段：

```text
schema_version
seed
project_digest
load_validation
project
config
baseline
incremental
full_recompute
comparison
```

`baseline` 和 `full_recompute` 包含：

- `per_request`：每条请求的完整明细。
- `timeout_requests`：超时请求完整记录。
- `unreachable_requests`：不可达请求完整记录。
- `connections`：连接创建、关闭、分配数、复用数和请求列表。
- `totals`：明细总数。
- `accounting`：按入口与请求类型聚合的账目。

单条请求的关键字段包括：

```text
request_id, status, connection_id, connection_reused, new_connection,
connection_reuse_count, active_requests_on_connection,
arrival_batch_rank, pool_queue_position, connection_queue_position,
pool_wait_seconds, connection_wait_seconds, total_wait_seconds,
initial_instance_id, instance_id, reroutes, reroute_delay_seconds,
processing_delay_seconds, start_time_seconds, finish_time_seconds,
total_latency_seconds, timed_out, deadline_met,
dominant_delay_component, timeout_attribution,
unreachable, unreachable_reason, delay_breakdown_seconds
```

## 账目口径

账目分组键为 `(entrance_id, request_type)`，所有值只从逐请求明细计算：

```text
reuse_hit_rate = reuse_hits / request_count
average_wait_seconds = sum(total_wait_seconds) / request_count
average_processing_seconds = sum(processing_delay_seconds) / completed_count
new_connections = count(new_connection == true)
timeout_count = count(timed_out == true)
```

同时输出分子、分母和 `aggregation_formula`，可用 `baseline.per_request` 或 `full_recompute.per_request` 直接复算，不需要读取仿真内部状态。

## 确定性保证

- 生成器只使用 `random.Random(seed)`，所有实例、请求、采样和瞬断事件在同一 seed、同一生成参数下完全一致。
- 加权选择使用稳定 SHA-256 抽签，不使用 Python 进程随机化的 `hash()`。
- 时间推进使用整数微秒，输出统一舍入到 6 位小数。
- JSON 使用固定键排序；同一 seed 和参数下两次 CLI 输出完全相同。
- 不同 seed 会生成不同的请求到达、实例权重、时延采样和瞬断组合，可由 `project_digest` 区分。

## 测试

```bash
python3 -m unittest discover -v
```

测试覆盖固定 seed 复现、构造性装载错误、同刻优先级、两类等待分解、连接复用递增、瞬断转投、全实例不可用、唯一超时归因、账目复算，以及增量与全量逐请求一致。

