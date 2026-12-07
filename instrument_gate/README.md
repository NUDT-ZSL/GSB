# 仪器上传探针门禁编排内核

本项目只使用 Python 3 标准库，在 WSL Ubuntu 可直接运行。逻辑时刻、采集端
时间、预约窗口、等待时限和缺失时长全部使用整数毫秒，基准逻辑时刻默认为
`0`，不读取本机时区，也不生成墙钟时间。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-1148/instrument_gate

# 1. 生成固定种子样本与真值
python3 orchestrator.py generate --seed 42 --preset mixed

# 2. 用真值核对直接观测就绪度
python3 orchestrator.py verify

# 3. 计算门禁、持久化裁决与盲区排序
python3 orchestrator.py run --reset

# 4. 从快照恢复后按逻辑时刻诊断
python3 orchestrator.py diagnose --task TASK-B1 --at 18000
python3 orchestrator.py blindspots

# 5. 运行完整验收
python3 orchestrator.py acceptance --seed 7
```

默认产物：

| 路径 | 内容 |
| --- | --- |
| `data/*.json` | 仪器、预约、能力、依赖、上传、探针样本 |
| `truth/truth.json` | 缺失位置、重复到达真值、上传完成关系、预期门禁 |
| `truth/manifest.json` | 样本与真值文件 SHA-256 |
| `snapshots/gate_snapshot.json` | 裁决历史、依赖来源、可启动/拦截清单、盲区排序 |
| `acceptance/` | 七个独立验收场景及验收结果 |

## 数据契约

所有文件均为带 `schema_version` 的 UTF-8 JSON，按排序键和固定缩进输出。

### `instruments.json`

- `logic_step_ms`：逻辑时间线步长。
- `instruments[].endpoints[]`：端点 ID、角色、顺序。

### `reservations.json`

每项任务声明：

- `task_id`、`instrument_id`
- `window_start_ms`、`window_end_ms`
- `admission_ms`：受理时刻
- `gate_wait_ms`：等待时限，截止时刻为 `admission_ms + gate_wait_ms`

### `capabilities.json`

- `relations[]`：同仪器相邻端点能力关系。
- `source_endpoint_id`：替代测量端点。
- `target_endpoint_id`：需要推断的端点。
- `max_offset_ms`：允许向相邻逻辑时刻寻找替代证据的最大偏移。
- `supported_confidence`：实测邻居完整支撑时的置信度。
- `fallback_confidence`：无完整支撑时的默认置信度，强制不高于 `LOW`。
- `gate_inference.min_confidence`：门禁接受推断放行的最低置信度。

### `dependencies.json`

- `requirements[]`：任务到上传端点的依赖，`dep_id`、`required`。
- `task_edges[]`：任务到任务的有向依赖，语义为
  `task_id` 依赖 `depends_on_task_id`。

加载时会做环检测并输出拓扑信息；含环时门禁以 `GRAPH_CYCLE` 拦截。

### `uploads.json` / `probes.json`

- 上传记录包含端点、逻辑时刻、采集端时间、完成状态和文件名。
- 探针记录包含端点、逻辑时刻、采集端时间、`uploaded`/`missing` 状态。
- 同一端点同一逻辑时刻的探针记录按 `(client_ms, record_id)` 排序，最后一条
  为胜出记录，其余全部保留为“被覆盖记录”。

## 就绪度规则

每个依赖在每个期望逻辑槽位独立解析：

| 槽位状态 | 含义 | 直接就绪度 |
| --- | --- | --- |
| `UPLOADED` | 胜出探针为上传完成，且找到完成的对应上传 | `READY` |
| `UNOBSERVED` | 整段没有任何探针记录，不用零值替代 | `UNKNOWN` |
| `MISSING` | 胜出探针明确标记缺失 | `NOT_READY` |
| `COVERED_ONLY` | 胜出探针缺失，但上传证据只存在于被覆盖记录 | `NOT_READY` |
| `UPLOAD_INCOMPLETE` | 探针声称上传，但没有完成上传记录 | `NOT_READY` |
| `CONFLICT` | 被覆盖记录指向不同上传文件 | `NOT_READY` |

聚合规则：

- 任一阻塞槽位：`NOT_READY`。
- 无阻塞但有未观测槽位，或期望时间线为空：`UNKNOWN`。
- 所有期望槽位均 `UPLOADED`：`READY`。

依赖明细同时保存 `observed_status`（推断前）与 `effective_status`（应用推断
后），因此不会用推断结果覆盖原始观测。

## 邻居推断

当依赖的缺失/未观测区间在受理时刻附近，且槽位没有硬性上传失败时，按
`capabilities.json` 的相邻端点关系推断：

- 所有缺失槽位都由同一替代端点的实测就绪槽位支撑：
  `mode=NEIGHBOR_MEASURED`、`support_type=MEASURED_NEIGHBOR`。
- 替代端点实测未就绪：推断 `NOT_READY`，同样属于实测支撑。
- 无声明关系、替代端点同样无观测、或证据未覆盖全部缺口：
  `mode=NO_SUPPORT_DEFAULT`、`support_type=UNSUPPORTED_DEFAULT`，
  推断值 `UNKNOWN`，置信度强制为 `LOW`。
- 推断 `READY` 只有在置信度达到 `gate_inference.min_confidence` 时才影响
  门禁；`UNKNOWN/LOW` 永远不会被当作已就绪放行。
- 推断依据逐槽位保存替代端点、来源槽位、来源记录、上传 ID、偏移和来源
  就绪度。

## 门禁规则

从受理时刻开始，候选评估时刻包括：

- 受理时刻；
- 等待期内的逻辑步长边界；
- 等待期内新到达的上传/探针采集端时间；
- 截止时刻本身（包含边界）。

每次评估只使用 `client_ms <= 评估时刻` 的记录，并按当前已到期时间线计算
依赖。任一候选时刻所有必需依赖均为 `READY` 即放行。截止时刻仍未放行时：

- 存在 `effective_status=NOT_READY`：`DEPENDENCY_NOT_READY`，并记录首个
  阻塞依赖。
- 无未就绪但存在 `effective_status=UNKNOWN`：
  `INSUFFICIENT_EVIDENCE`，并记录首个未知依赖。

快照顶层 `gate_summary` 输出可启动任务集合和拦截清单。

## 盲区排序

盲区清单按端点统计预约窗口并集内的连续探针缺口，包含：

- 仪器、端点、起止逻辑时刻（右开区间）和累计缺失时长；
- 缺口类型：`NO_OBSERVATION`、`MISSING_MARKER`、`PROBE_GAP`；
- 直接支撑任务数和下游任务数；
- 被最新裁决拦截的下游任务数；
- 是否跨越某个受理时刻，以及是否因此标记优先巡检。

排序键依次为：

1. 拦截下游任务数降序；
2. 直接支撑任务数降序；
3. 累计缺失时长降序；
4. 端点 ID 升序。

缺口跨越受理时刻且其下游存在被拦截任务时，标注：
`MISSING_CROSSES_ADMISSION_BOUNDARY_WITH_BLOCKED_DOWNSTREAM`。

## 快照与重入

`run` 会加载已有快照并追加裁决，不覆盖历史。每条裁决保存：

- 全部依赖的直接观测、有效结论、置信度和来源记录；
- 推断模式、替代依据和是否实际应用；
- 候选门禁评估轨迹；
- 与同一任务上一次受理的 `comparison`，包括结论变化与逐依赖来源变化。

再次受理同一任务：

```bash
python3 orchestrator.py run \
  --task TASK-C1 \
  --admission-ms 16000
```

`diagnose --task ... --at LOGICAL_MS` 会从快照中选择该逻辑时刻之前最近一次
已持久化裁决。诊断视图是只读的；若原因码与依赖来源明细不一致，只输出
`POSSIBLE_GATE_RULE_MISMATCH`，不会改写裁决。

## 样本生成与注入

固定种子生成七个预设：

| 预设 | 用途 |
| --- | --- |
| `mixed` | 常规混合样本、任务图、推断放行、两类拦截和盲区排序 |
| `full_missing` | 探针与上传全无记录，验证证据不足拦截 |
| `full_missing_markers` | 逐槽位显式缺失标记，验证未就绪拦截 |
| `deadline_boundary` | 截止时刻包含边界、零等待和边界拦截 |
| `cross_admission` | 缺失区间跨越受理时刻并触发优先巡检 |
| `neighbor_inference` | 相邻端点实测支撑的 `HIGH` 推断放行 |
| `duplicates` | 较晚到达者胜出与“仅有被覆盖上传”拦截 |

注入语法：

```bash
python3 orchestrator.py generate \
  --seed 99 \
  --preset mixed \
  --missing 'INS-A:PRIMARY:9000:12000:no_records:uploads_false' \
  --duplicate 'INS-A:AUX:10000:uploaded:1500:missing:800' \
  --skew 'INS-A:PRIMARY:13000:15000:700'
```

- `--missing ENDPOINT:START:END[:no_records|missing_markers[:uploads_true|uploads_false]]`
- `--duplicate ENDPOINT:LOGICAL:WINNER_STATUS:WINNER_DELAY:COVERED_STATUS:COVERED_DELAY`
- `--skew ENDPOINT:START:END:OFFSET_MS`

同一 `seed + preset + 注入参数` 重复生成时，全部样本、真值和 manifest 逐字节
一致。验收脚本会实际生成两份并逐文件比较。

## 验收

`python3 orchestrator.py acceptance --seed 7` 当前检查项包括：

- 固定种子逐字节稳定；
- 已知缺失位置与直接观测就绪度一致；
- 探针全无记录时 `UNKNOWN -> INSUFFICIENT_EVIDENCE`；
- 显式缺失标记时 `NOT_READY -> DEPENDENCY_NOT_READY`；
- 截止时刻 `13000ms` 恰好到达仍可放行，零等待分支正确；
- 缺失跨受理时刻时拦截，并在盲区排序中标记优先巡检；
- 相邻实测推断为 `NEIGHBOR_MEASURED/HIGH`，无支撑默认为 `LOW`；
- 较晚到达记录胜出，仅有被覆盖上传时拦截；
- 新进程从快照恢复并按逻辑时刻回看；
- 原因码矛盾只触发配置告警、不改写持久化裁决；
- 同一任务再次受理能标注结论变化。

验收结果写入 `acceptance/acceptance_results.json`，任一检查失败时退出码为
`1`。
