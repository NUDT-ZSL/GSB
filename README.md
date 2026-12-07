汛期强降雨期间，防洪闸站的闸站遥测采集服务与远程控制确认服务需要按水位、闸门开度与流量遥测事件弹性伸缩副本。部分闸站的水位探针在洪峰前后断续缺失，控制服务的伸缩指标序列出现空窗，运维值班员既无法判断当前副本数是依据真实水位负载还是缺失继承值做出，也难以在缩容后控制确认延迟与误扩容浪费边缘节点之间取舍。值班员手头只有逐逻辑时刻到达的多闸站多类型遥测事件流、各服务的伸缩声明，以及记录每次调整的本地文件，需要一套在本机反复运行的裁决内核，把遥测空窗转化为带置信度的估计指标，并据此给出可逐条复核的副本决策。

任务环境与准备：
准备 Python 3 运行环境，仅使用标准库实现遥测事件读取、缺失估计、副本裁决与账本持久化，无需安装第三方包或配置外部服务。
在工作区创建题目所需目录与空文件，运行生成器与裁决内核均以本机文件为输入输出，可直接在 Linux（WSL Ubuntu） 终端执行。

业务要求：
1. 解析多闸站多类型遥测事件文件，把水位、闸门开度与流量记录按逻辑时刻对齐到各闸站时间线；对同一闸站同一类型在同一时刻重复到达的记录取采集端时钟较晚者并标注被覆盖记录，对整段无任何记录的时刻标记为未观测而非零值，同时标识每段探针缺失区间所属的闸站、指标类型与采集端点。
2. 对缺失区间依据同闸站水位—开度—流量的门限关系估计指标值：优先用同站另一类型指标按门限关系反推，其不可用时改用上下游相邻闸站同一时刻的传播关系插补；每个估计值附置信度标注，并标明替代依据来自哪个闸站或哪条关系，无法给出任何依据的区间明确标记为不可估计。
3. 以实测或估计指标对照伸缩声明中的阈值计算逐逻辑时刻的期望副本数，并施加冷却窗口与最大伸缩步长约束；逐次调整记录方向、调整前后副本数、触发所用指标是否为估计值、是否被冷却或步长抑制及抑制原因，未观测且不可估计的时刻保持当前副本数并记录保持理由。
4. 对承担远程闸门控制确认职责的服务施加最小保留副本约束，缩容裁决不得使其副本数低于声明的保留下限；输出该服务逐时刻的存活保护清单与容量满足度判定，容量不足时标注缺口副本数，并说明是否因遥测盲区而加固保留。
5. 汇总遥测盲区清单，按闸站端点与累计缺失时长排序，给出建议补采的闸站端点顺序及其依据；同一闸站若缺失区间跨越冷却窗口边界或与相邻站估计置信度偏低同时出现，需在清单中标注该端点优先巡检的理由。
6. 生成结构化核验报告，逐时刻列出本轮决策所用指标的来源（实测、同站关系估计、邻站传播估计或不可估计）、置信度与最终裁决理由，使值班员可逐条对照遥测事件复核副本数变化；报告字段须能定位到具体闸站、指标类型与缺失区间。
7. 提供按固定种子生成各闸站水位、开度与流量遥测事件流的生成器，注入已知位置的探针缺失段、采集端时钟偏差与告警事件，并随样本写出缺失位置与门限关系真值；相同种子重复生成得到逐字节一致的事件文件与真值文件，使缺失估计与副本裁决可在固定输入上复算。
8. 维护逐时刻决策审计账本并持久化到本地文件，记录每次伸缩当时所用指标来源、置信度、冷却与步长抑制原因；账本追加写入且重复运行同一输入不产生重复条目，进程中断后重跑能从已有账本继续对照，使事后可区分误扩容源于遥测缺失还是阈值设置。

验收：
以生成器内嵌缺失位置与门限真值核对盲区估计与置信度，并用水位陡升探针全缺、相邻站流量反向、缺失跨冷却窗口三类样本复核副本裁决与审计账本。

## 实现与快速开始

本工作区提供仅依赖 Python 3 标准库的裁决内核：

```bash
cd /home/liang/feedback/uid42a8691e-default-1143

# 生成三类样本并完成裁决、真值验收、幂等/断点续跑核验
python3 run_acceptance.py --out samples

# 三项标准库测试
python3 -m unittest discover -s tests -v
```

也可以单独运行生成器和裁决内核：

```bash
# 生成全部场景；各场景使用各自固定种子
python3 generate_samples.py --scenario all --out samples

# 生成单一场景
python3 generate_samples.py \
  --scenario steep_level_blackout --seed 1041 \
  --out samples/steep_level_blackout

# 对已有文件运行裁决
python3 run_decision.py \
  --events samples/steep_level_blackout/events.jsonl \
  --scaling samples/steep_level_blackout/scaling.json \
  --ledger samples/steep_level_blackout/ledger.jsonl \
  --out samples/steep_level_blackout/decision

# 用真值复核
python3 -m floodgate verify \
  --sample samples/steep_level_blackout \
  --decision samples/steep_level_blackout/decision \
  --acceptance samples/steep_level_blackout/acceptance.json
```

## 目录

- `floodgate/generator.py`：固定种子样本、缺失段、时钟偏差、重复记录、告警与关系真值。
- `floodgate/align.py`：JSONL 解析、逻辑时刻对齐、重复记录覆盖、未观测缺口建模。
- `floodgate/estimator.py`：同站门限关系反推、邻站传播插补、来源与置信度。
- `floodgate/scaler.py`：阈值目标、冷却窗口、最大步长、控制保留下限与容量缺口。
- `floodgate/blindspots.py`：端点级盲区汇总、冷却边界/低置信度优先巡检标记。
- `floodgate/ledger.py`：追加式审计账本、`run_id` 去重、中断续跑。
- `floodgate/report.py`、`floodgate/runner.py`：结构化报告与端到端编排。
- `floodgate/verify.py`：用生成器真值核对估计、置信度、裁决和账本。
- `samples/<scenario>/`：生成样本、裁决结果、账本和验收报告。
- `tests/test_floodgate.py`：标准库 `unittest` 回归测试。

## 输入数据契约

### 遥测事件 `events.jsonl`

每行一个 JSON 对象。必填字段：

```json
{"event_id":"evt-001","logical_tick":9,"logical_time":"2026-07-01T08:09:00+08:00","station_id":"S1","metric":"water_level","endpoint":"S1-WL-01","value":5.12,"collector_clock":"2026-07-01T08:08:22+08:00"}
```

- `metric` 支持 `water_level`、`gate_opening`、`flow` 及常见别名。
- `logical_tick` 为整数逻辑时刻；若缺失，可用 `logical_time` 加伸缩声明中的 `timeline.start_time` 推导。
- 同一 `(station_id, metric, logical_tick)` 的重复记录按 `collector_clock` 较晚者获胜；若时钟相同，则按输入顺序与 `event_id` 确定性裁决。所有落选记录写入 `duplicates.json`。
- `event_kind=alert` 的对象作为告警保留，不参与指标值计算。
- 没有任何记录的逻辑时刻保持为 `unobserved`，不会写成零值。

### 伸缩声明 `scaling.json`

关键字段：

```json
{
  "timeline": {"start_tick": 0, "end_tick": 35, "step_seconds": 60},
  "station_chain": ["S1", "S2", "S3"],
  "relations": [{
    "relation_id": "S1-LEVEL-FROM-FLOW-OPENING",
    "station_id": "S1",
    "target_metric": "water_level",
    "kind": "linear",
    "inputs": [{"metric": "flow", "coefficient": 1.11}],
    "intercept": -8.0,
    "base_confidence": 0.88
  }],
  "services": [{
    "service_id": "gate-control-confirm",
    "role": "remote_control_confirm",
    "initial_replicas": 3,
    "min_replicas": 2,
    "min_retained_replicas": 3,
    "max_replicas": 8,
    "max_step": 1,
    "cooldown_ticks": 3,
    "aggregation": "max",
    "indicators": [{
      "station_id": "S1",
      "metric": "water_level",
      "thresholds": [
        {"at_least": 0.0, "replicas": 3},
        {"at_least": 4.5, "replicas": 4}
      ]
    }]
  }]
}
```

关系支持：

- `linear`：目标指标由同站多个指标线性反推，输入必须在该时刻有实测；
- `piecewise_linear`/`table`：按门限表插值；
- 同站关系优先，其次才使用上下游相邻站同刻传播；
- 邻站传播比值从同期实测重叠时刻的比值中位数学习，也可由 `propagation_relations` 显式声明；
- 相邻站符号相反、预测值相互冲突或相对偏差过大时，置信度乘方向冲突惩罚，并在报告中标记 `direction_conflict`。

阈值表按 `at_least` 升序匹配：取不超过当前指标值的最高门槛对应副本数。服务默认采用各指标目标的 `max`，也支持 `sum`。

## 裁决规则

1. 有实测或可用估计时，计算指标目标并夹在服务 `min_replicas`/`max_replicas` 范围内。
2. 必需指标未观测且无法估计时，保持当前副本数，理由为 `telemetry_blind_spot_hold`。
3. 估计置信度低于 `min_confidence_for_scaling` 时保持当前副本数，理由为 `low_confidence_hold`；该低置信度仍保留在账本中供复核。
4. 每次实际调整最多改变 `max_step` 个副本；未达到目标时标记 `step_limited`。
5. 调整后进入 `cooldown_ticks` 个逻辑时刻冷却；冷却内请求的升降容被抑制并保持原副本，标记 `cool_down_blocked`。冷却结束后的第一个时刻恢复裁决。
6. 控制确认服务在缩容时强制不低于 `min_retained_replicas`，并在每个时刻输出保护清单。
7. `capacity.required_replicas` 为指标目标（经保留下限加固）；若因冷却/步长导致当前副本不足，输出 `shortfall_replicas`。

## 输出文件

裁决目录包含：

- `decision_report.json`：逐时刻、逐服务的指标来源、置信度、门槛、事件依据、裁决理由、冷却/步长抑制和容量满足度；
- `estimates.jsonl`：每个缺失时刻的估计值、来源类型、置信度、关系/邻站依据；
- `missing_intervals.json`：缺口定位信息（闸站、指标、端点、起止时刻、估计摘要）；
- `blind_spots.json`：按端点累计缺失时长排序的补采清单、优先巡检理由和推荐顺序；
- `control_protection.json`：控制确认服务逐时刻存活保护清单；
- `duplicates.json`：重复到达记录及被覆盖记录；
- `alerts.json`：告警事件；
- `run_summary.json`：输入哈希、账本追加/续跑摘要和输出路径。

`decision_report.json` 的每条指标记录均包含 `station_id`、`metric`、`endpoint`、`source`、`confidence`、`missing_interval_id`（估计时）、实测 `event_id`、被覆盖 `overridden_event_ids` 以及关系/邻站依据，可逐条回到事件流复核。

## 审计账本

- 账本为 JSONL，一次运行对应一个由事件文件 SHA-256、伸缩声明 SHA-256 和内核版本共同计算的 `run_id`。
- 每个 `(run_id, service_id, logical_tick)` 只有一条 `ledger_id`；重复运行同一输入只读取已有条目，不追加重复行。
- 每次追加后 `flush + fsync`；若进程中断留下未闭合尾行，下一次运行会忽略损坏尾行并修复换行后继续。
- 重新运行会从已有账本读取每个服务最后条目的摘要，报告 `resumed_from_tick`，并补齐缺失的安全条目。
- 账本保留估计来源、置信度、缺口编号、冷却/步长原因及容量缺口，并用 `trigger_classification` 区分实测阈值伸缩、遥测估计伸缩、盲区保持和低置信度保持，可事后判断误扩容来源。

## 固定种子与验收样本

样本名称与固定种子：

- `steep_level_blackout`：`1041`，S1 水位在陡升段 `tick 9..23` 全缺，用同站流量+开度反推；
- `adjacent_flow_reverse`：`2042`，S2 水位/流量缺口，S1 与 S3 流量方向相反，邻站估计置信度降至 `0.341` 并触发控制服务保持；
- `cooling_gap`：`3043`，S1 水位缺口跨越冷却窗口，`tick 17..18` 同站输入与相邻水位同时不可用，形成不可估计保持。

生成器使用 SHA-256 派生伪噪声而非普通随机数；同一场景、种子、输出格式重复生成时 `events.jsonl`、`scaling.json`、`truth.json` 逐字节一致。`truth.json` 写出：

- 每个缺失区间的真实取值范围、端点、期望估计来源与置信度边界；
- 三站三类指标的真值序列；
- 门限关系系数、重复记录获胜/被覆盖真值、告警与采集端时钟偏差；
- 按估计来源区分的数值验收容差。

`run_acceptance.py` 对三个场景分别执行生成、裁决、真值核对，并额外验证：

- 同种子重新生成逐字节一致；
- 同输入重跑账本零追加、`decision_report.json` 字节一致；
- 截断账本后续跑补齐条目且无重复；
- 控制服务保留下限、最大步长、冷却窗口和容量缺口计算一致；
- 缺水位的同站估计、流量反向的低置信度、跨冷却窗口不可估计三类验收断言。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖生成确定性、逻辑时刻对齐、重复时钟覆盖、未观测非零值、两类估计来源与置信度、冷却/步长、控制保留下限、盲区排序与优先巡检标记、账本幂等和三类真值验收。

## 关键假设

- 输入时间均为同一时区的逻辑时刻；采集端时钟只用于重复记录裁决，不改变逻辑对齐。
- 同站关系输入必须是当前时刻的实测记录；若输入本身缺失，优先降级到相邻站同刻传播，而不是链式猜测。
- 邻站传播只用最近的上游/下游可用站；流量符号冲突或上下游预测相对偏差超过声明阈值时降低置信度，不静默提升为高置信度。
- 控制确认服务的“容量满足”以指标目标经保留下限加固后的需求为准；因冷却或步长造成的差值为缺口，但不会突破最大副本数。
