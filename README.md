# 售后备件供应链路故障推演器

面向备件目录查询、库存可用量、订单受理、调拨派发与仓储回执链路的确定性故障推演工具。仅使用 Python 3 标准库，包含事件引擎、业务影响映射、限流/隔离预案比较、抢修排序、SQLite 快照和独立朴素全量重放校验器。

## 快速开始

```bash
# 1. 重建固定种子场景（seed=20261129）
python3 tools/generate_scenario.py

# 2. 推演、写入 SQLite，并输出完整 JSON
python3 main.py run \
  --scenario scenario/input \
  --db artifacts/spares_sre.db \
  --out artifacts/latest_run.json

# 3. 用独立朴素全量推进逐事件核对，并验证恢复残留、隔离单调性与数据库快照
python3 main.py verify \
  --scenario scenario/input \
  --main-result artifacts/latest_run.json \
  --db artifacts/spares_sre.db \
  --out artifacts/acceptance_report.json

# 4. 导出最近一次结果或版本号清单
python3 main.py export --scenario spares-supply-20261129 --db artifacts/spares_sre.db \
  --out artifacts/export_latest.json
python3 main.py history --scenario spares-supply-20261129 --db artifacts/spares_sre.db

# 5. 标准库测试
python3 -m unittest discover -s tests -v
```

## 目录

```text
main.py                         命令行入口
spares_sre/normalize.py         输入读取、指纹、归一与冲突清单
spares_sre/engine.py            逻辑时刻事件引擎、可达集合、首次失效路径
spares_sre/business.py          环节与服务站的业务影响汇总
spares_sre/analysis.py          限流/隔离预案比较、评分与动作清单
spares_sre/persistence.py       SQLite 当前快照、明细表与版本历史
spares_sre/runner.py            单场景编排
tools/generate_scenario.py      固定种子场景生成器
tools/naive_replay.py           不依赖主引擎的朴素全量前缀重放器
tools/verify_acceptance.py      验收核对器
scenario/input/                 固定种子输入
tests/test_acceptance.py        标准库单元测试
artifacts/                      JSON、SQLite 与验收报告
```

## 输入契约

输入目录必须包含四个文件。解析后的语义 JSON 参与 SHA-256 输入指纹计算，文件格式和修改时间不影响指纹。

### `registry.json`

```json
{
  "scenario_id": "spares-supply-20261129",
  "services": [
    {
      "record_id": "REG-SVC-002",
      "service_id": "svc-catalog",
      "dc": "dc-east",
      "team": "catalog-oncall",
      "business_level": 5,
      "stages": {
        "query": {"weight": 1.0, "required": true},
        "order_acceptance": {"weight": 0.15, "required": false}
      },
      "stations": ["ST-001", "ST-002"]
    }
  ],
  "edges": [
    {
      "record_id": "REG-EDGE-001",
      "edge_id": "edge-gateway-catalog",
      "from": "svc-gateway",
      "to": "svc-catalog",
      "capacity": 1200,
      "current_load": 720
    }
  ]
}
```

归一规则：

- 同一 `service_id` 首次声明为规范记录；后续重复声明写入错误清单，不覆盖首条记录。
- 缺少机房归属时归一为 `UNASSIGNED`，写入 `missing_dc`，推演继续。
- `capacity < current_load` 时写入 `capacity_below_current_load`，保留原始承接量，并以容量上界钳制推演用承接量。
- 未知端点的边、非法容量、未知探测服务等记录会被跳过并写入可定位到 `file + record_id` 的错误清单。
- 探测延迟采用最近秩分位；默认 `p50/p95/p99`，可由 `probes.json` 或策略声明覆盖。

### `probes.json`

```json
{
  "scenario_id": "spares-supply-20261129",
  "percentile_levels": [50, 95, 99],
  "samples": [
    {
      "probe_id": "PRB-0001",
      "service_id": "svc-catalog",
      "dc": "dc-east",
      "latency_ms": 43.05
    }
  ]
}
```

### `events.json`

```json
{
  "scenario_id": "spares-supply-20261129",
  "events": [
    {
      "event_id": "EVT-20261129-001",
      "logical_time": 10,
      "kind": "failure",
      "target": {"type": "service", "id": "svc-catalog"},
      "severity": 0.92,
      "sensitivity_threshold": 0.6,
      "capacity_loss_ratio": 0.0,
      "affected_requests": 480
    },
    {
      "event_id": "EVT-20261129-011",
      "logical_time": 70,
      "kind": "failure",
      "target": {"type": "edge", "id": "edge-inventory-order"},
      "severity": 0.9,
      "sensitivity_threshold": 0.6,
      "capacity_loss_ratio": 0.55,
      "affected_requests": 310
    },
    {
      "event_id": "EVT-20261129-004",
      "logical_time": 30,
      "kind": "recovery",
      "target": {"type": "service", "id": "svc-catalog"}
    }
  ]
}
```

### `capacity_policy.json`

```json
{
  "scenario_id": "spares-supply-20261129",
  "business_stages": ["query", "order_acceptance", "transfer_dispatch"],
  "latency_percentiles": [50, 95, 99],
  "rate_limit": {"incoming_capacity_ratio": 0.35},
  "score_weights": {
    "affected_requests": 0.001,
    "downstream_blast_radius": 1.5,
    "propagation_depth": 2.0,
    "business_level": 1.0
  }
}
```

## 推演语义

### 事件与失效

- 事件按 `(logical_time, event_id)` 固定升序处理；输入数组顺序不影响结果。
- 故障事件在 `severity >= sensitivity_threshold` 时生效。
- 服务故障使该节点成为根因；恢复事件清除该服务当前直接故障。
- 边故障按 `capacity_loss_ratio` 降低有效容量。有效容量小于有效承接量时边中断，目标服务首次受影响路径记为 `[上游服务, 目标服务]`；否则仅降容，不传播。
- 边容量冲突在归一化时已用容量上界钳制承接量，因此不会无事件自动形成中断。
- 已失效服务沿所有出边传播；隔离预案目标仍可本地失效，但不再沿其出边传播。

### 可达集合与首次路径

每个事件后从当前直接故障节点和中断边目标做多源最短路径推进：

1. 传播深度最小优先。
2. 深度相同时按完整路径的服务标识逐段字典序最小。
3. 每个服务只保留唯一首次失效路径。

`failure_timetable` 记录每个服务在整个时间线上第一次受影响的事件、逻辑时刻、路径和深度。

### 业务影响

- `query`、`order_acceptance`、`transfer_dispatch` 分别映射为查询不可用、订单拒绝、调拨停滞。
- 环节损失比例是非必需服务登记权重之和，封顶为 `1.0`；只要任一 `required=true` 的服务失效，整个环节记为不可用且损失比例为 `1.0`。
- 服务站影响按服务登记的服务站并集统计。
- 输出同时包含 `stage_summary`、`station_summary`、`affected_station_count` 和总环节损失。

### 预案

- 限流：目标服务的所有入边有效承接量钳制为 `capacity * incoming_capacity_ratio`。可解除部分因容量折损导致的边中断。
- 隔离：目标服务仍可因自身或入边故障而受影响，但不再向出边传播。
- 两类预案均重放全部事件，与基线比较受影响服务数、受影响服务站数、各环节损失和总环节损失。
- 隔离是传播集合的子集操作，验收器逐根因检查 `after_count <= before_count` 且受影响集合为基线子集。

### 评分与动作

```text
score =
  w_affected_requests * affected_requests +
  w_downstream_blast_radius * downstream_blast_radius +
  w_propagation_depth * max_propagation_depth +
  w_business_level * business_level
```

候选根因来自全部生效故障事件；服务事件归到目标服务，边事件归到目标服务。评分按分值降序、业务等级降序、服务标识升序稳定排序。每个服务只输出一个动作：

- 隔离综合收益大于等于限流且为正：`isolation`
- 限流综合收益为正：`rate_limit`
- 两类预案均无收益：`repair`

每个动作同时携带中文 `action_label`（抢修/限流/隔离）、原因和支撑预案变化量。

### 恢复分类

每个恢复事件后以及最终状态输出：

- `recovered_services`：曾经受影响且当前已不受影响。
- `still_failed_services`：当前受影响且存在直接服务故障或中断边。
- `unreachable_due_to_upstream`：当前受影响但没有自身直接故障，仅因上游未恢复而不可达。

`tools/naive_replay.py` 对第 `k` 个事件从初始状态重放 `1..k`，再做一次全图推进。验收器逐事件比较失效集合、首次路径、环节/服务站影响和恢复分类；若有差异，报告首个偏差的 `event_id` 与 `service_id`。

## SQLite 留档

默认数据库为 `artifacts/spares_sre.db`，主要表：

- `scenarios`：场景当前指纹、当前推演标识与版本。
- `runs`：当前完整 JSON 快照和摘要。
- `event_results`：逐事件失效集合、首次路径、环节与服务站汇总、恢复分类。
- `plan_results`：每个候选根因的限流与隔离比较。
- `repair_actions`：排序后的唯一动作清单。
- `scenario_history`：被新指纹替换的旧版本元数据。

同一场景保存新输入指纹时，`runs` 及其明细在事务中整体删除并写入新快照，版本号递增；旧版本只保留版本元数据。同一指纹重复保存只替换当前快照，不增加历史版本。`export` 返回最近一次完整结果及 `history_versions` / `all_versions`。

## 验收结果

当前固定种子场景包含 12 个事件、3 条归一冲突，最终残留：

- 已恢复：`svc-catalog`、`svc-inventory`
- 仍失效：`svc-order-api`（中断边目标）
- 仅上游不可达：`svc-dispatch`、`svc-warehouse`

验收器结果写入 `artifacts/acceptance_report.json`，其中 `summary.passed=true`、`first_mismatch=null`，并确认隔离预案服务数不增、SQLite 快照与当前推演一致。
