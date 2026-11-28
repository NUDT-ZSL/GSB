# 电网计量通信路径规划器

面向变电站电能计量装置的确定性通信回传路径规划工具。实现只使用 Python 3 标准库，不依赖网络、外部服务或第三方包。

## 能力范围

- 整份工程引用完整性校验：站点、供电所、计量装置、运营商、候选路径、业务流五元组、优先级、采样、健康度阈值、链路事件。
- 同逻辑时刻多探测采样确定性聚合，逐时刻输出 `available/degraded/down` 状态、状态轨迹和迁移触发采样。
- 按业务优先级、带宽需求、最大时延和加权路径得分选择主用路径，并按首跳不共享规则选择备用路径。
- 同刻多业务流争用同一路径时，按优先级升序、业务流标识升序裁决；高优先级优先占用，剩余流量向其他可用路径均衡。
- 链路故障/恢复事件影响分析、主备切换、重新选路、不可达标记、稳定窗口频繁切换标记。
- 供电所 × 优先级 SLA 账目，包含活跃时隙、违规时隙、超限时长、路径利用和逐业务流违规明细。
- 参数调整后的增量重算：依赖闭包只重算受影响业务流，再与全量重算逐流逐时刻复核。
- 固定种子的确定性工程生成器，以及人工构造的验收样本。

## 快速开始

要求 Python 3.10 或更高版本。

```bash
python3 main.py demo
python3 main.py fixture --out examples/acceptance_project.json
python3 main.py plan --input examples/acceptance_project.json --out examples/acceptance_plan.json
python3 -m unittest discover -s tests -v
```

`demo` 会运行人工验收样本和生成器样本，并验证增量/全量一致性。所有检查通过时退出码为 `0`。

常用命令：

```bash
# 固定种子生成工程
python3 main.py generate --seed 42 --sites 4 --times 12 --out project.json

# 只校验，valid=false 时退出码 2
python3 main.py validate --input project.json

# 全量规划
python3 main.py plan --input project.json --out plan.json

# 应用补丁后全量规划
python3 main.py plan --input project.json \
  --patch examples/patch_path_thresholds.json --out patched_plan.json

# 增量重算；省略 --baseline 时自动先做一次原工程全量规划
python3 main.py incremental --input project.json \
  --patch examples/patch_weights.json --out incremental.json
```

`--patch` 也接受内联 JSON：

```bash
python3 main.py incremental --input project.json \
  --patch '{"policy":{"sla_tick_seconds":2}}'
```

## 目录

```text
main.py                         命令行入口和公共 API 转出
grid_comm_planner/
  validation.py                 整份工程校验和拒绝
  errors.py                     稳定错误码和错误记录
  model.py                      输入别名解析和规范化
  health.py                     采样聚合、状态分类和轨迹
  selection.py                  加权得分、主备规则
  engine.py                     逐时刻选路、争用、切换、加载和汇总
  sla.py                        供电所 × 优先级 SLA 与路径利用
  patch.py                      参数补丁
  incremental.py                受影响闭包与全量逐流逐时刻复核
  generator.py                  确定性工程生成器
  fixtures.py                   人工验收样本
  cli.py                        命令行实现
tests/test_planner.py           标准库 unittest 测试
examples/                       补丁示例
```

## 公共 Python API

```python
from grid_comm_planner import (
    build_acceptance_project,
    compare_plans,
    compute_path_health,
    generate_project,
    incremental_replan,
    plan_project,
    validate_project,
)

project = generate_project(seed=42)
report = validate_project(project)       # 不抛异常，返回 valid/errors
health = compute_path_health(project)    # 只计算路径状态轨迹
plan = plan_project(project)             # 无效工程抛 ProjectValidationError
baseline = plan_project(project)
result = incremental_replan(project, {
    "paths": {"P-01-1": {"health_thresholds": {"max_latency_ms": 8}}}
}, baseline_plan=baseline)

assert result["comparison"]["consistent"] is True
```

`ProjectValidationError.as_dict()` 返回与 CLI `validate` 相同的拒绝报告。

## 输入工程模型

最小结构如下。解析器也接受少量常见别名，但推荐使用这里给出的字段。

```json
{
  "schema_version": "1.0",
  "supply_offices": [
    {"id": "SO-1", "name": "第一供电所"}
  ],
  "operators": [
    {"id": "OP-A", "name": "专线A"}
  ],
  "stations": [
    {
      "id": "MASTER",
      "kind": "master",
      "supply_office_id": "SO-1",
      "devices": [
        {
          "id": "MASTER-MT",
          "device_type": "metering_terminal"
        }
      ]
    },
    {
      "id": "ST-1",
      "supply_office_id": "SO-1",
      "devices": [
        {
          "id": "ST1-SM1",
          "device_type": "smart_meter"
        },
        {
          "id": "ST1-MT1",
          "device_type": "metering_terminal"
        }
      ]
    }
  ],
  "paths": [
    {
      "id": "P1",
      "endpoints": {
        "source_station_id": "ST-1",
        "destination_station_id": "MASTER"
      },
      "operator": "OP-A",
      "access_type": "fiber",
      "first_hop": "FH-A",
      "capacity_mbps": 20,
      "health_thresholds": {
        "max_latency_ms": 60,
        "max_loss_pct": 2,
        "min_bandwidth_mbps": 5,
        "degraded_latency_ms": 90,
        "degraded_loss_pct": 4,
        "degraded_min_bandwidth_mbps": 2
      },
      "samples": [
        {
          "time": 0,
          "latency_ms": 10,
          "loss_pct": 0.2,
          "available_bandwidth_mbps": 20
        }
      ]
    }
  ],
  "business_flows": [
    {
      "id": "F1",
      "five_tuple": {
        "source_station_id": "ST-1",
        "source_device_id": "ST1-MT1",
        "destination_station_id": "MASTER",
        "destination_device_id": "MASTER-MT",
        "service": "remote_control"
      },
      "flow_type": "control_command",
      "priority": 1,
      "bandwidth_mbps": 8,
      "max_latency_ms": 60,
      "start_time": 0,
      "end_time": 7,
      "candidate_path_ids": ["P1"]
    }
  ],
  "events": [
    {
      "id": "E1",
      "time": 2,
      "type": "fault",
      "path_id": "P1",
      "reason": "链路中断"
    }
  ],
  "policy": {
    "score_weights": {
      "latency": 0.5,
      "loss": 0.3,
      "bandwidth": 0.2
    },
    "backup_rule": {
      "mode": "strict",
      "require_first_hop_disjoint": true
    },
    "stability_window": 3,
    "flap_switch_threshold": 2,
    "failback_enabled": true,
    "failback_stable_ticks": 1,
    "balance_weight": 0.08,
    "sla_tick_seconds": 1
  },
  "simulation": {
    "times": [0, 1, 2, 3, 4, 5, 6, 7]
  }
}
```

### 引用校验

以下情况会拒绝整份工程，不会产生部分规划结果：

- 路径源/宿端点不存在，或业务流引用未声明站点/装置。
- 装置类型不受支持，或装置所属站点与业务流五元组不匹配。
- 路径运营商未声明、首跳缺失、容量非法。
- 业务流优先级无效、五元组缺项、候选路径不存在、带宽/时延约束无效。
- 路径没有采样，或采样字段不是非负有限数值。
- 路径没有有效健康度阈值。阈值可写在路径 `health_thresholds`，也可由 `policy.default_health_thresholds` 或顶层 `health_thresholds` 提供默认值。
- 链路事件引用未知路径或类型/时刻无效。

错误记录固定包含：

```json
{
  "code": "E_PATH_ENDPOINT_UNKNOWN",
  "field_path": "paths[0].source_station_id",
  "message": "候选路径 'P1' 的源端点 'MISSING' 不存在",
  "station_id": "MISSING",
  "path_id": "P1",
  "flow_id": null,
  "event_id": null
}
```

## 确定性规则

### 逻辑时刻与状态

- `simulation.times` 给出逻辑时刻；省略时由采样、事件和业务流起止时刻推导，整数小范围会补齐逐时刻序列。
- 业务流活跃区间为 `start_time <= time <= end_time`。
- 路径在某个时刻采用不晚于该时刻的最近一次聚合采样；没有采样时为 `unknown`。
- 同刻多采样聚合：
  - 时延：算术均值。
  - 丢包率：算术均值，单位为百分比。
  - 可用带宽：保守最小值。
  - 同刻采样稳定排序：采样标识、测量值、原输入索引。
- 健康状态：
  - `available`：三项指标均在可用阈值内。
  - `degraded`：超出可用阈值，但未超出降级阈值。
  - `down`：任一指标超出降级阈值。
- 降级阈值未显式给出时，默认时延为可用上限的 `1.5` 倍、丢包为 `2` 倍、最小带宽为 `0.5` 倍。
- 显式链路故障事件在恢复前强制路径为 `down`；恢复事件后重新采用采样状态。纯采样迁移记录在 `sample_transitions`，事件覆盖后的迁移记录在 `transitions`。

### 选路得分

得分是成本，越低越好：

```text
score =
  w_latency  * (latency_ms / flow.max_latency_ms)
  + w_loss   * (loss_pct / 100)
  + w_bandwidth * (1 - min(1, available_bandwidth / capacity_reference))
```

主用候选必须同时满足：

- 路径状态为 `available`。
- 路径时延不超过业务流最大时延。
- 路径可用带宽和仲裁后的剩余带宽不少于业务流需求。

候选同分时按路径标识升序。争用导致首选路径放不下时，替代路径按“得分 + 负载均衡惩罚”排序，惩罚系数由 `balance_weight` 控制。

### 主备关系

- 业务流优先级 `1` 最高，数值越大优先级越低；同优先级按业务流标识升序。
- 默认 `backup_rule.mode = strict`，备用路径必须与主用路径首跳不同。
- `prefer` 优先选择首跳不共享路径，没有时才允许共享首跳。
- `any` 允许任意首跳；实现仍优先列出不共享首跳的候选。
- 每个业务流每时刻输出首选路径、实际主用路径、备用路径、加权得分、候选路径明细和首跳差异说明。

### 争用和切换

- 同一时刻按 `(priority, flow_id)` 升序处理活跃业务流，采用整条业务流带宽分配，不做部分满足。
- 高优先级先获取带宽；后续业务流首选路径剩余带宽不足时转向其他满足时延和带宽约束的可用路径。
- 争用记录包含争用路径、容量、请求量、裁决顺序、每个业务流的去向、改道和不可达列表。
- 当前路径仍健康且可容纳时保持，减少无意义抖动。
- 主用路径故障/降级/超约束时优先尝试上一时刻备用路径，再尝试当前最佳候选。
- 原锚定主用路径恢复并连续满足 `failback_stable_ticks` 后切回。
- 稳定窗口 `stability_window` 内路径间切换次数达到 `flap_switch_threshold` 时标记频繁切换，并列出最近时刻候选路径的状态、得分和不可选原因。
- 无可行路径时标记不可达并输出候选路径说明；恢复时记录重新可达切换。

### SLA

- 账目按 `供电所 × 优先级` 汇总，同时提供按供电所、按优先级汇总。
- 一个逻辑时刻计为一个时隙，时隙时长由 `sla_tick_seconds` 指定。
- 达标条件：该时隙实际出口路径时延不超过业务流约束、路径状态为 `available`、分配带宽不少于需求。
- 输出活跃时隙、达标时隙、违规时隙、时延超限时长、不可达时长、可用率、路径利用和逐业务流违规明细。
- `sla.traceability.flow_accounts` 可逐项追溯组账目中的业务流计数和超限时长。

## 增量重算

补丁支持：

- `policy`、顶层策略字段，如 `score_weights`、`backup_rule`、`sla_tick_seconds`。
- `paths` / `path_overrides`，按路径标识合并字段。
- `path_health_thresholds`，按路径标识更新健康度阈值。
- `business_flows` / `flows` / `flow_overrides`，按业务流标识合并字段。
- `events`、`stations`、`operators`、`supply_offices`、`simulation`。
- `set` 数组，按 `field_path` 和 `value` 精确写入，例如：

```json
{
  "set": [
    {
      "field_path": "paths[0].health_thresholds.max_latency_ms",
      "value": 45
    }
  ]
}
```

受影响业务流集合由以下来源构成并做闭包：

- 修改路径的健康阈值、采样、首跳、容量等：使用该路径的业务流。
- 修改业务流：该业务流。
- 修改事件：引用事件路径的业务流。
- 修改全局计分权重、备用规则、回切/均衡/抖动策略：全部业务流。
- 修改站点、装置、供电所、运营商结构或逻辑时刻网格：全部业务流。
- 与已受影响业务流共享候选路径且活跃时间重叠的业务流：加入闭包，避免争用外溢造成不一致。
- `affected_flow_ids` 可在补丁中补充强制受影响业务流。

增量结果包含：

- `affected_flow_ids`、`reused_flow_ids`、`affected_sources`。
- `plan`：增量规划结果，未受影响业务流直接复用基线逐时刻记录和切换记录。
- `comparison`：与全量重算逐流逐时刻比较的选择字段、首个不一致位置、比较计数和闭包迭代记录。
- `comparison.consistent=true` 表示逐流逐时刻一致；否则 `first_mismatch` 与 `first_inconsistency_time` 指出首个差异。

纯 SLA 参数调整不会触发业务流重算，但会重新生成 SLA 账目。

## 输出结构

主要字段：

- `path_status.<path_id>`：采样轨迹、迁移、事件覆盖轨迹、阈值和运营商/首跳。
- `flows.<flow_id>.per_time`：逐时刻活跃状态、首选/主用/备用路径、得分、候选明细、切换原因和争用去向。
- `flows.<flow_id>.selection_overview`：首个/最近活跃时刻的主备路径摘要和实际使用过的主用路径集合。
- `flows.<flow_id>.switches`：该业务流切换记录。
- `flows.<flow_id>.unreachable`：不可达记录。
- `flows.<flow_id>.flapping`：频繁切换窗口和候选路径说明。
- `contention_records`：同刻争用裁决。
- `event_impacts`：故障/恢复事件受影响业务流、发生切换和不可达的业务流。
- `path_loads`：逐时刻路径容量、分配量、剩余量、利用率和承载业务流。
- `sla.by_supply_office_priority`：供电所 × 优先级 SLA 账目。
- `summary`：路径、业务流、状态、切换、争用、频繁切换和负载摘要。

所有 JSON 输出使用稳定排序，浮点数统一保留至多 6 位小数，不包含运行时间、随机 UUID 等非确定性字段。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖固定种子确定性、引用校验、同刻采样聚合、故障/降级迁移、首跳不共享、优先级争用、高优先级带宽保持、切换/回切/频繁切换、SLA 可追溯、增量复用和首个不一致定位。
