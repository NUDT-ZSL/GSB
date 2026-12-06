# 细胞显微分割推理租约实验平台

这是一个可在本机反复运行的确定性内核。它把显微影像分割副本的请求、完成与
续租事件映射到整数逻辑时刻，在共享推理卡的时间片容量和显存容量内发放租约，
对到期未释放的副本执行有理由、可复核的驱逐，并把被驱逐副本重新排入等待队列。

平台还实现了：

- 固定种子事件流与可重新生成的 JSON 样例。
- 独立的参考租约调度器，逐事件比较发放、到期、驱逐和重排。
- SQLite 事件账本、版本管理、服务重启复用与版本变化识别。
- FastAPI 查询接口。
- 逐时刻容量守恒审计、利用率、长期闲置和长期积压报告。

## 快速开始

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# 只运行内核与独立参考调度器，打印完整事件账本
python3 -m app.cli run --output artifacts/run-report.json

# 重新生成固定种子事件流（默认种子 20261206）
python3 scripts/generate_events.py \
  --seed 20261206 \
  --output data/events.json

# 启动服务；首次启动自动写入 data/ledger.db
uvicorn app.main:app --host 127.0.0.1 --port 8000

# 或
python3 -m app.cli serve --host 127.0.0.1 --port 8000
```

服务入口：

- Swagger UI: `http://127.0.0.1:8000/docs`
- 健康检查: `http://127.0.0.1:8000/health`

运行测试：

```bash
pytest -q
```

## 仓库结构

```text
app/
  config.py            配置加载
  validation.py        副本/设备声明校验与事件流校验
  state_machine.py     生产租约内核
  reference.py         独立参考调度器与逐事件比对
  metrics.py           从事件账本重算利用率、等待、闲置与积压
  store.py             SQLite 账本
  service.py           启动、运行、版本与查询编排
  main.py              FastAPI 应用
  event_generator.py   固定种子事件生成器
  cli.py               run / validate / generate-events / serve 命令
data/
  replicas.json        副本声明
  devices.json         设备清单
  config.json          逻辑时刻、评分公式、填充策略、统计阈值
  events.json          固定种子请求/完成/续租事件流
scripts/
  generate_events.py   事件流生成入口
tests/                 校验、内核、参考比对、容量与 API 测试
```

## 声明格式

副本声明 `data/replicas.json`：

```json
{
  "replicas": [
    {
      "replica_id": "scanner-a-long-01",
      "scanner_group": "scanner-a",
      "memory_required_mb": 7000,
      "estimated_slices": 7,
      "retention_weight": 2.0
    }
  ]
}
```

设备清单 `data/devices.json`：

```json
{
  "devices": [
    {
      "device_id": "shared-infer-0",
      "time_slice_capacity": 10,
      "time_slice_seconds": 30,
      "memory_capacity_mb": 12000
    }
  ]
}
```

`time_slice_capacity` 是同一逻辑时刻最多可被租约占用的时间片总量。每个租约按
`estimated_slices` 占用该预算；同一时刻所有活动租约的时间片之和不得超过设备
容量，显存之和不得超过 `memory_capacity_mb`。当前共享卡场景调度到设备清单的
默认设备（事件流可显式提供顶层 `device_id`）。

事件流 `data/events.json` 支持三类逻辑事件：

```json
{
  "seed": 20261206,
  "events": [
    {"event_id": "evt-001", "tick": 0, "type": "request", "replica_id": "r1"},
    {"event_id": "evt-002", "tick": 5, "type": "renew", "replica_id": "r1", "extra_slices": 1},
    {"event_id": "evt-003", "tick": 8, "type": "complete", "replica_id": "r1"}
  ]
}
```

调度完全使用整数 `tick`，内核不读取系统时钟。SQLite 的 `created_at` 只用于
账本元数据，不参与任何调度决定。

统计时域由 `simulation_end_tick` 显式配置；为避免漏掉最后一个请求之后的到期，
内核还会把时域延伸到“最后一个输入事件时刻 + 最长单批时长”。

## 内核语义

### 初始租约状态表

读取声明后，为每个副本建立以下字段：

`replica_id`、`scanner_group`、`memory_required_mb`、`estimated_slices`、
`retention_weight`、`lease_state=IDLE`、`lease_id`、`request_tick`、
`queued_since_tick`、`queue_position`、`granted_tick`、
`occupied_interval`、`expected_expiry_tick`。

可通过 `GET /api/v1/replicas` 查询，初始表会随版本持久化到 SQLite。

### 同一逻辑时刻的事件顺序

为保证逐次运行可复现，同一 `tick` 内固定按以下顺序处理：

1. `complete`：完成并释放租约。
2. `renew`：在到期前显式续租。
3. `request`：请求入队。
4. 到期检查：未完成的租约标记为 `LEASE_EXPIRED`。
5. 驱逐裁决：执行 `EVICTION_DECISION`，必要时产生 `LEASE_EVICTED`。
6. 发放：尽可能向等待队列发放新租约。

同一时刻可发放多个副本时，先按 `retention_weight` 降序、再按
`replica_id` 升序稳定排序后依次发放。发放记录包含开始时刻、结束时刻、
预计到期时刻、占用区间、时间片量、显存和等待时长。
若该次发放来自被驱逐副本，还会记录 `regrant_after_evicted_lease_id` 与
`eviction_to_regrant_ticks`，可直接回看驱逐到再获租约的间隔。

### 队列和驱逐评分

等待队列优先级：

```text
priority_score =
    priority.retention_weight_factor * retention_weight
  + priority.waiting_tick_factor   * waited_ticks
```

分数高者靠前；再以保留权重降序、副本标识升序稳定排序。被驱逐副本按该公式重算
入队位置，并输出位置、分数、等待时长和预计再获租约时刻。

到期未释放副本的驱逐评分：

```text
eviction_score =
    eviction.retention_weight_factor * retention_weight
  + eviction.waiting_tick_factor    * waited_ticks
```

选择评分最低的到期副本。每选一个就重新检查等待队首是否已可容纳；一旦足够即
停止，因此同一时刻只驱逐足够的数量。裁决记录包含候选评分、公式、下一等待者
所需容量、被选副本集合和每个被驱逐租约让出的时间片量与区间。

驱逐后卫队审计会输出 `queue_position`、`replay_order_match`、
`no_duplicate_lease`、`no_replica_loss`。重排结果与把该副本逐条插入后的独立
推演顺序一致。

### “差一片”边界与残片填充

当等待队首需要的时间片比当前剩余片数正好多一片（`shortfall=1`）时，内核输出
`RESIDUAL_FILL_DECISION`，二选一：

- `wait_for_next_time_slice`：等待下一可用时刻。
- `fill_residual_with_combination`：从其他等待副本中挑选一个尽可能填满残片的
  组合并先发放，队首继续等待。

该决定记录 `free_time_slices_before`、`head_needed_time_slices`、被选组合、
`filled_time_slices`、`residual_time_slices_after_fill` 和判定依据。
`head_lease_split=false` 明确表示不会把队首租约拆成跨时间片的两个发放入口。

### 容量与统计

每个逻辑时刻都会从账本事件重算：

- 活动租约时间片之和及设备容量。
- 活动显存之和及显存容量。
- 时间片利用率与显存利用率。
- 各副本累计和最长连续队列等待时长。

配置中显式给出闲置与积压阈值：

```json
"thresholds": {
  "idle_utilization_ratio": 0.2,
  "idle_min_consecutive_ticks": 5,
  "backlog_wait_ticks": 3
}
```

报告输出连续至少 `idle_min_consecutive_ticks` 个时刻、利用率低于
`idle_utilization_ratio` 的 `long_idle_device_time_slices`；以及总等待超过
`backlog_wait_ticks` 的 `long_backlog_replicas`。报告中的
`recomputable_from_event_ledger` 会校验账本重算结果与内核逐时刻统计一致。

任一时刻时间片或显存越界时，容量审计返回整数业务码 `3001` 和具体违规
`tick`、设备、占用值与容量。

## 样例事件与预期结论

固定种子 `20261206` 生成的样例包含一次明显溢出和一次“差一片”边界：

- tick 0：低保留权重长批 `scanner-a-long-01` 获得 7 片租约。
- tick 4：`scanner-c-flow-01` 与 `scanner-a-mini-01` 同时获得租约。
- tick 5：`scanner-a-mini-01` 显式续租 1 片。
- tick 7：长批到期未完成；`EVICTION_DECISION` 选择它并让出 7 片。
  重排位置为 2，预计再获租约时刻为 13。
- tick 9：队首需要 5 片而剩余 4 片，正好差一片；选择 3 片 + 1 片的
  等待组合填满残片，残余为 0。
- tick 12：仍差一片且无可用组合，判定等待下一时间片，残余为 4。
- tick 13：`scanner-c-fast-01` 和已等待 5 片的 `scanner-b-probe-01`
  同时获得租约。
- tick 18：被驱逐的长批重新获得租约；tick 20/21/22 根据种子收到完成事件。
- tick 22 至 32：连续闲置，进入长期闲置时间片清单。
- `scanner-a-long-01`、`scanner-b-probe-01`、`scanner-c-fast-01` 分别等待
  11、5、4 片，超过阈值 3，形成一个 A 组、两个其他扫描仪分组的积压清单。

样例运行产生 13 个关键调度事件，独立参考调度器比对结果为 0 不一致、业务码
`4001` 未触发；容量审计峰值为时间片 `10/10`、显存 `10000/12000`，业务码
`3001` 未触发。

## API

所有查询都可显式传 `version=<ledger_version>`；省略时使用当前版本。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /health` | 健康、当前版本、容量与参考比对码 |
| `POST /api/v1/validate` | 校验副本/设备声明，返回整数业务码与副本标识 |
| `GET /api/v1/replicas?version=` | 初始租约状态表 |
| `GET /api/v1/leases?replica_id=&from_tick=&to_tick=&event_type=&version=` | 租约事件、理由和重叠租约记录 |
| `GET /api/v1/leases/events?...` | 同上 |
| `GET /api/v1/devices/{device_id}/utilization?from_tick=&to_tick=&version=` | 逐逻辑时刻利用率 |
| `GET /api/v1/reports/idle-backlog?version=` | 闲置、积压和可重算校验报告 |
| `GET /api/v1/reports/summary?version=` | 账本摘要 |
| `GET /api/v1/comparison?version=` | 参考调度器逐事件不一致清单与原因 |
| `GET /api/v1/audit/capacity?version=` | 逐时刻容量守恒审计与业务码 |
| `GET /api/v1/ledger/current` | 当前账本、前一版本、版本变化状态 |
| `GET /api/v1/ledger/versions` | 所有账本版本 |
| `GET /api/v1/ledger/{version}` | 按版本读取同一份账本 |
| `GET /api/v1/ledger/{version}/bundle` | 按版本读取完整事件、租约、利用率与审计 |

查询示例：

```bash
curl 'http://127.0.0.1:8000/api/v1/leases?replica_id=scanner-a-long-01&from_tick=5&to_tick=20'
curl 'http://127.0.0.1:8000/api/v1/devices/shared-infer-0/utilization?from_tick=0&to_tick=15'
curl 'http://127.0.0.1:8000/api/v1/reports/idle-backlog'
curl 'http://127.0.0.1:8000/api/v1/ledger/current'
```

`event_type` 可传 `LEASE_GRANTED`、`LEASE_RENEWED`、`LEASE_EXPIRED`、
`LEASE_EVICTED` 等，也可传简写 `grant`、`renew`、`expired`、`eviction`。

## 业务码

| 整数码 | 含义 |
| --- | --- |
| `1001` | 副本声明缺失字段 |
| `1002` | 保留权重非正数 |
| `1003` | 副本字段格式/数值非法 |
| `1004` | 副本标识重复 |
| `2001` | 设备声明缺失字段 |
| `2002` | 设备时间片容量非法 |
| `2003` | 设备显存上限非法 |
| `2004` | 设备标识重复 |
| `2006` | 设备字段格式/数值非法 |
| `2101` | 事件流字段或事件类型非法 |
| `2102` | 逻辑时刻或查询区间非法 |
| `2103` | 事件引用未知副本 |
| `3001` | 容量守恒越界，报告违规逻辑时刻 |
| `4001` | 内核与独立参考调度器存在不一致事件 |
| `5001` | 同版本账本指纹冲突 |
| `5002` | 请求的账本版本不存在 |

## SQLite 账本与版本

默认数据库为 `data/ledger.db`，可用环境变量 `LEASE_DB_PATH` 覆盖。持久化内容
包括：

- `ledger_versions`：版本、来源指纹、种子、前一版本、创建元数据。
- `kernel_events`：逐事件账本与理由。
- `initial_states`：初始租约状态表。
- `leases`：租约区间、显存、状态、续租次数。
- `utilization`：逐设备逐时间片利用率。
- `comparisons`：参考调度器比对结果。
- `capacity_audits`：容量约束审计。
- `metrics_reports`：闲置、积压与重算报告。

服务首次启动时会运行内核并写入当前 `ledger_version`。再次启动且配置/事件来源
指纹相同时直接读取已有账本，不重复追加事件。不同版本会新增账本并记录
`previous_version` 和 `version_changed=true`。如果复用同一版本号但内容指纹
发生变化，则返回 `5001` 冲突，旧账本仍可按其原始版本标识读取。

## CLI

```bash
# 校验声明并输出整数业务码
python3 -m app.cli validate \
  --replicas data/replicas.json \
  --devices data/devices.json

# 运行完整内核、参考比对和统计报告
python3 -m app.cli run \
  --config data/config.json \
  --replicas data/replicas.json \
  --devices data/devices.json \
  --events data/events.json \
  --output artifacts/run-report.json

# 重新生成固定种子事件流
python3 -m app.cli generate-events --seed 20261206 --output data/events.json
```
