# 酒店推理服务离线弹性伸缩内核

这是一个仅使用 Python 标准库、可本地重复运行的离线伸缩核对工具。它读取固定种子生成的酒店、推理服务、请求流、副本台账、促销日历和异常事件，逐窗口核算负载与排队，执行带预热、扩容冷却窗和缩容保护窗的迟滞伸缩，迁移缩容候选副本的在途请求，并输出可逐字节复现的 JSON 报告。

## 快速开始

环境要求：Linux/WSL、Python 3.9+，不需要第三方包。

```bash
# 生成固定种子样例（结果与仓库内的 samples/sample_project.json 一致）
python3 run.py --generate-only samples/sample_project.json

# 跑完整报告并输出到终端
python3 run.py --input samples/sample_project.json

# 写 report.json 和按固定顺序编号的分节文件
python3 run.py --input samples/sample_project.json --output reports

# 用外部促销事件文件覆盖输入工程中的 incremental_update
python3 run.py \
  --input samples/sample_project.json \
  --update samples/event_update.json \
  --output reports

# 跑测试
python3 -m unittest discover -s tests -v
```

`--output` 以 `.json` 结尾时写单个报告文件；否则视为目录，写 `report.json` 和 `01_...json` 至 `09_...json` 分节文件。未提供 `--input` 时，CLI 会用 `--seed`（默认 `20261130`）在内存中生成样例。

## 输入工程

样例位于 `samples/sample_project.json`，由 `hotel_autoscaler/sample.py` 使用固定种子确定性生成。所有时间单位均为毫秒，时间窗口采用左闭右开区间 `[start_ms, end_ms)`。

主要字段：

- `config`：`seed`、`window_seconds`、`horizon_seconds`、`warmup_seconds`、`scale_out_cooldown_seconds`、`scale_in_protection_seconds`、`target_utilization`、副本上下限和预测窗口数。
- `stores`：门店清单。
- `services`：推理服务清单，包含 `spec`、单副本并发上限 `concurrency_limit` 和最近完成时延 `recent_completion_ms`。每个服务可覆盖副本上下限。
- `replicas`：副本运行台账，状态为 `ready`、`starting`、`failed` 或 `retired`；每条副本可带自己的最近完成时延。
- `requests`：逐请求到达流，包含门店、服务、`arrival_ms`、`sample_count` 和相对到达时刻的 `deadline_latency_ms`。
- `promotions`：门店—服务—时段促销/节假日事件，`multiplier` 用于容量预测。
- `anomalies.cancelled_requests`：取消事件，含 `request_id` 与 `cancel_at_ms`。
- `anomalies.replica_start_failures`：新副本启动失败事件，可指定 `replica_id`，也可只指定 `service_id` 让内核匹配一个启动中的副本。
- `anomalies.migration_target_full`：迁移目标满载/容量保护事件，可指定服务、源副本和时刻。
- `incremental_update`：可选的示例事件补丁；CLI 在没有 `--update` 时使用它生成增量一致性报告。

请求流表示基础需求。促销日历只影响决策点的前向容量预测，不篡改已经到达的请求；利用率、排队和截止延迟核算始终基于实际请求流。多个事件重叠时取最大的 `multiplier`，避免重复叠乘。

## 声明规则

### 负载与排队

1. 每个副本有 `concurrency_limit` 个 FIFO 并发槽。请求按 `(arrival_ms, request_id)` 排序后派发。
2. 对每个候选副本，取最早空闲槽，计算 `start=max(arrival, slot_free)`、`finish=start+replica.recent_completion_ms`；选择预计完成最早的目标，平局依次按当前在途数、副本 ID 排序。
3. `queue_position` 是请求到达时该副本仍在运行的请求数加一。`wait_ms=max(0,start-arrival)`，超期量为 `max(0,finish-arrival-deadline_latency_ms)`。
4. 每窗口每副本利用率为请求服务区间与该窗口重叠时长除以该副本在本窗口的实际可用容量 `available_ms * concurrency_limit`；`queue_length` 是窗口结束时刻仍未完成的请求数，其中 `waiting_at_end` 是尚未开始的请求。
5. `tightest_deadline_ms` 是该窗口内实际请求的最小截止延迟。

### 伸缩决策

每个窗口起点是一个决策点。对服务 `s`：

```text
required = ceil(
  max(预测到达数 * service.recent_completion_ms)
  / (window_ms * concurrency_limit * target_utilization)
)
desired = clamp(required, service.min_replicas, service.max_replicas)
```

预测到达数来自实际请求数乘以促销日历系数。预测范围覆盖当前窗口及后续 `max(lookahead_windows, ceil(warmup/window))` 个窗口。

- 扩容：若 `desired > 已就绪数 + 启动中数`，按差额创建 `starting` 副本，`effective_at_ms = decision_at_ms + warmup_ms`。若生效时刻落在窗口中间，副本从该时刻起即可接单，窗口容量按实际可用时长计入。
- 扩容冷却：同一服务距上次扩容决策不足 `scale_out_cooldown_ms` 时阻止扩容，并写入受阻清单。
- 缩容：仅处理已就绪副本。保护窗同时检查两点：服务最近一次伸缩生效后是否满 `scale_in_protection_ms`，以及每个候选副本自就绪后是否满保护窗。
- 缩容候选按“在途请求数降序、最近完成时延降序、副本 ID 升序”排序，优先合并繁忙/较慢副本的在途请求。
- 有在途请求的候选副本必须先完成迁移；迁移失败的源副本不会被下线。被保护窗覆盖的副本不会被下线。
- 缩容生效时刻为决策时刻；若因迁移失败只下线部分候选，决策差额会保留并在下一决策点重新计算。

### 迁移与守恒

迁移采用全有或全无策略：一个源副本的所有在途请求必须能放入保留副本，否则不迁移、不下线。每个保留副本最多接收不超过其 `concurrency_limit` 个在途请求。

迁移时按目标副本当前在途数最少、副本 ID 升序选目标，重新计算新队列位置、等待、预计完成和超期量。每个迁移批次都输出：

```text
source_in_flight_before = migrated + source_in_flight_after
```

全局守恒式为：

```text
total_request_records =
  cancelled_before_dispatch + assigned_requests + unassigned_requests
```

迁移只重排请求归属，不增加或删除请求。

### 异常声明

- 到达前取消：`cancel_at_ms <= arrival_ms` 时，请求不进入派发队列，也不计入负载。
- 到达后取消：作为迟到取消记录，请求仍保留在守恒台账中，避免在线服务已接收请求后造成总量失衡。
- 副本启动失败：匹配满足 `created_at_ms <= fail_at_ms < ready_at_ms` 的启动中副本；将其标记为 `failed` 并从计划容量移除。冷却窗和保护窗计时基准均校正为失败时刻。
- 迁移目标满载：指定事件会使匹配的缩容迁移失败；源副本及其在途请求保留，记录到异常日志和决策依据。未匹配到迁移的事件也会以 `unmatched` 记录。
- 无就绪副本可派发的请求会进入超时风险清单，并给出 `unassigned_reason`，不会静默丢失。

## 增量重算

事件补丁通过 `event_id` 执行 upsert/remove。增量依赖闭包为：

```text
变更事件的门店—服务—重叠窗口
  -> 决策预测 lookahead 波及窗口
  -> 受影响服务因副本数、冷却窗、保护窗具有状态性，向后延伸到观测末端
```

未受影响服务的决策直接复用缓存；受影响服务的决策点重新计算。随后对修改后的工程做全量重算，逐服务、逐决策点比较：

- `first_divergence`：首个分歧决策点，完全一致时为 `null`；
- `first_divergence_reason` / `divergence_reason`：分歧字段或原因；
- `recomputed_decision_points`、`reused_decision_points`：闭包内/外决策点；
- `recomputed_decisions`：闭包内重算后的完整伸缩决策；
- `recomputed_decision_count`、`reused_decision_count`、`compared_decision_count`；
- `consistent`：是否与全量重算逐决策点一致。

## 报告顺序

CLI 输出和目录分节文件按以下固定顺序组织：

1. `utilization_curve`：逐窗口逐服务及逐副本利用率、排队长度、样本数、最紧截止延迟。
2. `timeout_risks`：逐请求的副本归属、队列位置、预计等待/完成时刻和预计超期量。
3. `scaling_decisions`：目标副本数、动作、数量、生效时刻、决策依据、候选排序和迁移失败依据。
4. `migration_records`：下线源副本、迁移目标、迁移前后队列位置/等待/完成/超期量。
5. `effect_summary`：副本数变化、累计扩缩容、资源占用、利用率、截止延迟达成率和异常影响。
6. `blocked_decisions`：因扩容冷却窗、缩容保护窗、启动中副本或迁移失败受阻的决策点。
7. `anomaly_log`：取消、启动失败、迁移目标满载及其他异常处理结果。
8. `conservation_audit`：全局请求守恒、迁移批次守恒和观测末端在途请求。
9. `incremental_consistency`：事件闭包、缓存复用、全量重算比对和首个分歧。

顶层 `meta` 位于所有分节之前。报告不写时间戳、绝对路径或随机值；请求、事件、决策、风险、迁移和异常都有稳定排序。同一输入多次运行输出逐字节一致。

## 测试覆盖

`python3 -m unittest discover -s tests -v` 覆盖：

- 解析构造的槽位排队、忙碌时长、利用率、队列长度与超期量；
- 到达前取消和守恒；
- 扩容预热、扩容冷却窗和缩容保护窗；
- 启动失败后冷却计时基准校正；
- 有在途请求的缩容迁移、迁移目标满载和迁移守恒；
- 增量闭包与全量重算逐决策点一致；
- 样例中的迁移、异常和受阻清单；
- CLI 连续运行逐字节一致及编号报告文件生成。
