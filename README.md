# 织造车间事件总线与停机处置内核

纯本地、单进程、确定性的织造事件处理组件。它把挡车、保全、质检终端上报的
任务与故障事件按逻辑时刻归并，生成唯一的停机处置账目、逐终端投递/过滤账目、
任务挂起撤销记录、织机与轴位占用状态，以及可中断后续跑的 SQLite 交接库。

实现仅依赖 Python 3 标准库，不需要外部消息服务、数据库服务或第三方包。

## 快速开始

```bash
# 1. 生成确定性验收数据（默认 450 台织机、8000 次停机、32 万条事件）
python3 -m loom_bus generate --output-dir run/data

# 2. 整批处理（默认 lean 档：48 MiB 排序块，面向 160 MiB RSS 预算）
python3 -m loom_bus run --input-dir run/data --output-dir run/out

# 3. 独立验收（含逐事件订阅复核、真值对比、占用/查询/交接对账）
python3 -m loom_bus validate \
  --data-dir run/data --output-dir run/out \
  --truth run/data/ground_truth.json

# 4. 按织机、轴位查询当前状态与处置步骤
python3 -m loom_bus query --state-db run/out/state.db --loom L0001
python3 -m loom_bus query --state-db run/out/state.db --axis AX-0001-1

# 5. 可选：展开为逐终端文件，或启动本地只读 HTTP 查询
python3 -m loom_bus materialize --output-dir run/out
python3 -m loom_bus serve --state-db run/out/state.db --port 8765
```

全套自动化测试：

```bash
python3 -m unittest discover -s tests -v
```

## 输入契约

`run` 可使用 `--input-dir` 自动发现台账、订阅声明和事件文件，也可显式传入：

```bash
python3 -m loom_bus run \
  --looms data/looms.json \
  --subscriptions data/subscriptions.json \
  --events data/events.jsonl data/chunks/*.jsonl \
  --output-dir run/out
```

支持 JSON、JSONL/NDJSON、CSV、TSV 和 `.gz` 文本文件。字段接受英文、snake_case、
camelCase 与常见中文别名。

### 织机台账

至少包含 `loom_id`、`variety` 和轴位清单。轴位可写成字符串数组或对象数组：

```json
{"loom_id":"L0001","variety":"V01",
 "axes":[{"axis_id":"AX-0001-1","position":"1"},
         {"axis_id":"AX-0001-2","position":"2"}]}
```

### 工位终端订阅

```json
{"subscriber_id":"MNT-01","subscription_id":"SUB-MNT-A",
 "terminal_type":"maintenance",
 "loom_min":1,"loom_max":450,
 "categories":["fault"],
 "varieties":["*"]}
```

- 织机范围：`loom_min`/`loom_max`、`loom_range`、`loom_ids`，也接受
  `L0001-L0450` 形式。
- 事件类别：`categories` 支持 `task`、`fault` 或具体事件类型；
  `event_types` 可直接限定具体类型。
- 品种条件：`varieties`/`products`，`*` 表示不限。
- 同一 `subscriber_id` 有多条声明时按 OR 合并；过滤账目记录首个未命中声明。

### 事件流

每行至少包含逻辑时刻、事件类型和织机编号：

```json
{"logical_time":12000,"event_id":"E0000000001","source_id":"ATT-01",
 "event_type":"warp_break","loom_id":"L0001","axis_id":"AX-0001-1",
 "position":"1","task_id":"","fault_id":"F00000001","variety":"V01"}
```

规范化事件类型：

| 类别 | 规范值 | 常见别名 |
|---|---|---|
| 任务 | `task_issue` | `issue`、`下达`、`派发` |
| 任务 | `beam_change` | `change_beam`、`换轴` |
| 任务 | `task_complete` | `complete`、`完成` |
| 任务 | `task_cancel` | `cancel`、`撤销` |
| 故障 | `warp_break` | `broken_warp`、`断经` |
| 故障 | `weft_break` | `broken_weft`、`断纬` |
| 故障 | `machine_stop` | `stop`、`停车` |
| 保全 | `maintenance_start` | `repair_start`、`保全开始` |
| 保全 | `maintenance_complete` | `repair_done`、`保全完工` |

可选关联字段：`fault_id`/`incident_id`/`stop_id` 用于同一故障跨来源合并，
`related_id`/`duplicate_of`/`source_event_id` 用于迟到补报关联。

## 处理语义

1. 所有输入先按 `(logical_time, event_id, 规范化字段)` 做全局稳定排序。
   任意文件分块、任意批次到达顺序都得到同一事件序列。
2. 同一织机从首个断经/断纬/停车报告进入停机窗口，直到保全完工为一次实际停机。
   窗口内其他来源、其他工位、相隔数千逻辑刻度的同故障报告只并入该处置；
   带相同 `fault_id` 的迟到报告或重复完工也不会新建第二次处置。
3. 停机开始时，该织机全部在途任务转为挂起；停机期间新下达的任务也直接挂起。
   保全完工时只撤销仍处于挂起态的任务；终态任务不会再次撤销。
4. 停机窗口保持织机和轴位占用。任务在窗口内完成或撤销时，轴位仍转为保全持有，
   直到保全完工才统一释放；未完工停机在交接结果中始终属于“占用中”。
5. 轴位按当前唯一占用方维护，并逐次记录归属变更；同一轴位先后被多台织机占用时，
   各段分别归入对应织机与处置，不重复计入当前占用。
6. 投递账目严格来自全局逻辑时刻序列，不因某台织机窗口内挂起或撤销而改变其他
   织机的下发先后。

## 输出文件

`--output-dir` 下主要文件：

- `dispositions.jsonl`：每次实际停机一条。含故障报告、重复报告、完工事件、
  起止时刻、处置步骤、在途/挂起/撤销/完成任务、释放的轴位。
- `dispatch_stream.jsonl`：逐事件一行，记录该事件对每个终端的投递或过滤裁决。
- `delivery_manifest.json`：终端、订阅声明、投递数、过滤数及原因分布。
- `occupancy.json`：最终当前占用。
- `occupancy_changes.jsonl`：逐次分配、任务脱离但保全持有、释放、冲突重分配记录。
- `handover.json`：最近处置的已释放/占用中集合、当前占用、最近变动和留存计数。
- `handover_released_axes.jsonl`：最近已完工处置对应的逐轴位释放明细。
- `metrics.json`：事件量、处置量、阶段耗时、吞吐、峰值 RSS 与资源档判定。
- `acceptance.json`：`validate` 的独立对账结果。
- `state.db`：SQLite 检查点和当前状态，可继续查询或恢复处理。

### 投递账目格式

每个事件一行：

```json
{"t":12000,"e":"E0000000001",
 "d":[[0,0,1]],
 "x":[[3,0,1,0]]}
```

- `d` 为 `[通道索引, 订阅索引, 投递序号]`；终端收到的序列就是该终端在 `d`
  中按行序出现的条目。
- `x` 为 `[通道索引, 订阅索引, 裁决序号, 原因码]`。每条均对应一个具体事件和
  一个具体订阅声明。
- `delivery_manifest.json` 的 `channels` 按 `channel_index` 排列，并给出每个
  通道的 `subscription_ids`；`dispatch_row_shape.reason_codes` 给出原因码映射：
  `0=loom_out_of_range`、`1=event_type_not_subscribed`、
  `2=category_not_subscribed`、`3=variety_mismatch`、`4=not_subscribed`。

需要逐终端文件时运行 `materialize`。它从同一 `dispatch_stream.jsonl` 展开
`deliveries/<终端>.jsonl` 与 `rejections/<终端>.jsonl`，不会重新计算或改变裁决。

## 查询、恢复与交接

```bash
# 当前占用 + 最近处置步骤 + 窗口内挂起/撤销任务
python3 -m loom_bus query --state-db run/out/state.db --loom L0361
python3 -m loom_bus query --state-db run/out/state.db --axis AX-0361-1

# 中断后继续。检查点默认每 25 万事件一次，可调整：
python3 -m loom_bus run --input-dir run/data --output-dir run/out \
  --resume --checkpoint-every 50000

# 重新物化交接结果
python3 -m loom_bus handover \
  --state-db run/out/state.db --output run/out/handover-now.json
```

检查点提交后的处置账目、占用和投递偏移都可恢复。恢复时输出文件会截断到最近
检查点偏移，再从全局排序游标继续，因此最终 `dispositions.jsonl`、
`dispatch_stream.jsonl` 和 `occupancy.json` 与不中断运行逐字节一致。

默认保留最近 12000 次处置（不低于要求的 8000 次），未完工处置始终保留。
占用变动日志为流式追加，320k 事件规模约数十 MiB；留存总量不超过 200 MiB。

HTTP 只读接口：

- `GET /health`
- `GET /query?loom=L0361&axis=AX-0361-1`
- `GET /handover`

## 分块一致性复核

```bash
python3 -m loom_bus check-chunks \
  --data-dir run/data --output-dir run/chunk-check
```

命令会分别读取整文件、逆序分块和轮转分块，比较 `dispositions.jsonl`、
`occupancy.json`、`dispatch_stream.jsonl`、`delivery_manifest.json` 的 SHA-256。
差异为 0 时退出码为 0。

## 资源策略

- `--profile lean`（默认）：48 MiB 外部排序块，阈值 40000 事件/秒且 RSS ≤ 160 MiB。
- `--profile fast`：128 MiB 排序块，适合内存更宽裕的机器；资源档验收以 `lean` 为准。
- 事件不分片常驻内存：外部排序按块溢出到临时 run 文件，处理时流式读取。
- 投递账目采用逐事件聚合行，不重复写十多万条相同事件字段。
- 占用变动采用流式 JSONL + SQLite 状态检查点，不把历史变动长期留在 Python 对象中。

本机实测（6 个终端）：

| 规模 | 实测 |
|---|---:|
| 450 织机 / 8000 停机 / 32 万事件 / 192 万裁决 | 52321.36 事件/秒，RSS 125.26 MiB |
| 600 织机 / 8000 停机 / 80 万事件 / 480 万裁决 | 60304.59 事件/秒，RSS 156.42 MiB |
| 处置、投递、挂起撤销、占用残留 | 全部为 0 差异/遗漏/重复 |
| 全流程含落盘吞吐（80 万事件） | 57497.83 事件/秒 |
| 资源档 | 80 万事件同时满足 60000/256MiB 与 40000/160MiB 两档 |
| 分块一致性 | 3 种分块/到达顺序，差异文件 0 |

带 20 个未完工停机的 30 万条事件批次另行验证：20 台织机保持占用并出现在
`occupying_set`，未进入已释放集合；按织机查询 20 台、按轴位查询 89 个，
与最终占用逐条一致。中断测试在 10 万条检查点处强杀后恢复，最终三个核心
产物与不中断运行逐字节一致。
