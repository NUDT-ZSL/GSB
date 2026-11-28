# 物业报修训练样本管道

这是一个只依赖 Python 标准库、固定种子可重复运行的本地样本管道。它把确定性工单流、设施台账版本、维保反馈事件、时间窗口、主记录裁决、内容哈希、增量闭包和断点续算组织成可审计的处理链。

默认项目根为 `artifacts/pipeline`，不会依赖真实物业系统、数据库或外部服务。

## 快速开始

环境要求：Python 3.10+，无需安装第三方包。

```bash
# 一条命令完成：生成 -> 应用全部回填事件 -> 独立校验
python3 pipeline.py demo

# 分步执行
python3 pipeline.py generate
python3 pipeline.py recompute
python3 pipeline.py verify

# 标准库测试
python3 -m unittest discover -s tests -v
```

也可以使用模块入口：

```bash
python3 -m property_samples demo
```

`demo` 会重建默认工作区并把最终样例、状态、报告和校验结果写入仓库内的 `artifacts/pipeline`。

默认种子 `20251129` 的基准结果：127 张工单、24 个设施、28 个台账版本、85 个基线样本、5 条业务错误；应用全部 5 条回填事件后为 86 个样本，直接哈希变化 14 个、排序牵连 45 个、重生成 9 个、删除 5 个。独立校验为 12/12 通过。

## 命令

### 生成基线

```bash
python3 pipeline.py generate [--root artifacts/pipeline] [--seed 20251129] \
  [--batch-size 20] [--force] [--json]
```

- 使用 `random.Random(seed)` 生成工单、设施台账和事件序列。
- 默认生成 127 条工单（含补报、重复报送和异常工单）、24 个设施、5 条回填事件。
- 目标目录若已有本管道的 manifest，会确定性重建；其他非空目录必须显式传 `--force`。
- 基线批次为 revision 0。

### 增量重算

```bash
python3 pipeline.py recompute [--root artifacts/pipeline] \
  [--event-id EVT-...]... [--resume] [--stop-after-batches N] [--json]
```

- 不传 `--event-id` 时按事件文件顺序应用所有未应用事件。
- 可重复传 `--event-id` 只应用指定事件。
- 每处理完一个受影响设施即提交一个可恢复批次。
- `--stop-after-batches N` 用于演示中断：提交 N 个设施批次后返回退出码 `75`。
- 恢复时使用：

```bash
python3 pipeline.py recompute --resume
```

### 独立校验

```bash
python3 pipeline.py verify [--root artifacts/pipeline] [--json]
```

校验器使用 `property_samples/reference.py` 中独立复写的解析、排序和哈希实现，不调用主实现的核心排序/哈希函数。报告写入 `reports/verification.json`；通过时退出码为 0，失败为 1。

### 追加自定义事件

```bash
python3 pipeline.py append-event --root artifacts/pipeline \
  --event-json '{"event_id":"EVT-CUSTOM-0001","kind":"ticket_status","effective_at":"2025-10-10T10:00:00","ticket_no":"WO-2025-000040","report_seq":1,"patch":{"status":"closed","resolution":"manual_backfill","duration_minutes":80}}'
```

也可以用 `--event-file event.json`。该命令先校验事件能在当前台账/工单状态下应用，随后原子更新 `inputs/events.jsonl`、manifest 和状态摘要；之后执行 `recompute` 即可。存在未完成检查点时拒绝追加。

## 输出目录

```text
artifacts/pipeline/
  inputs/
    tickets.jsonl           # 基线工单
    ledger.jsonl            # 设施台账版本历史
    events.jsonl            # 状态回填与台账版本更新事件
    manifest.json           # 种子、文件摘要、事件 ID
  state/
    revision-0000.json      # 每个已提交修订的完整状态
    revision-0005.json
    initial.json            # 基线状态
    current.json            # 当前状态
  batches/
    revision-0000.jsonl     # 基线训练批次
    revision-0005.jsonl     # 增量重算后的训练批次
    latest.jsonl            # 当前训练批次
  reports/
    generation.json         # 基线统计与业务错误
    recompute-0005.json     # 每次修订的重算报告
    recompute.json          # 最近一次重算报告
    recompute_progress.json # 最近一次检查点/完成状态
    traceability.jsonl      # 当前批次逐样本来源轨迹
    traceability-0005.jsonl
    verification.json       # 独立校验报告
  checkpoints/
    recompute_session.json  # 仅中断时存在
    batches/                # 已提交批次提交单
```

`latest.jsonl` 每行一个训练样本，顶层已经包含来源工单号、报送序号、设施、台账版本、楼栋房号、窗口边界和内容哈希。`traceability.jsonl` 为每个样本追加一行裁决候选、台账生效区间、排序键和批次位置。

## 数据语义

### 工单与台账

工单字段：

```text
ticket_no, report_seq, reported_at, building_id, room_no, facility_id,
facility_type, description, status, resolution, duration_minutes, urgency_label
```

台账版本字段：

```text
facility_id, version, effective_from, effective_to, building_id, room_no,
facility_type, maintenance_cycle_days, maintenance_records
```

报告时间 `t` 命中满足 `effective_from <= t < effective_to` 的台账版本；`effective_to = null` 表示当前仍然有效。

### 时间窗口

设命中版本的 `effective_from = A`，维保周期为 `C` 天，则：

```text
window_start = A + floor((t - A) / C 天) * C 天
window_end   = min(window_start + C 天, effective_to)
```

窗口以台账版本生效点为锚点，并在该版本失效点裁剪。楼栋归属变更必须通过新台账版本表达，因此任何窗口都不会跨越归属变更点。

### 主记录裁决与稳定排序

同一 `(facility_id, window_start, window_end)` 是唯一去重组。组内按以下规则选择主记录：

```text
max(ticket_no, report_seq)
完全相同时选择 source_line 最小者
```

补报可以增加更大的工单号或报送序号，从而成为主记录；完全重复的报送行不改变候选内容、最终顺序或哈希。

最终稳定排序键固定为：

```text
(reported_at, facility_id, window_start, window_end, sample_id)
```

`sample_id` 由 `[facility_id, window_start, window_end]` 的紧凑 JSON 取 SHA-256 前 24 位生成，即 `S-<24 hex>`。排序不依赖输入行顺序或批次执行顺序。

### 内容哈希协议

`content_hash` 为 `sha256:` 加 64 位小写十六进制。哈希载荷是固定字段顺序的 JSON 数组，使用 UTF-8 编码，序列化参数固定为：

```text
ensure_ascii=False, separators=(",", ":"), sort_keys=False, allow_nan=False
```

字段顺序如下：

```text
1  "repair-sample-content/v1"
2  source_ticket_no
3  source_report_seq
4  reported_at                 # 规范化为 YYYY-MM-DDTHH:MM:SS
5  source_ticket_building_id
6  source_ticket_room_no
7  facility_id
8  source_ticket_facility_type
9  description
10 status
11 resolution
12 duration_minutes
13 urgency_label
14 facility_version
15 facility_building_id
16 facility_room_no
17 maintenance_cycle_days
18 window_start
19 window_end
```

前 13 项覆盖来源工单全部参与字段，后 6 项覆盖台账版本、位置信息与窗口边界。`ordinal`、`sample_id`、来源行号和批次位置不参与哈希。

## 事件

### 工单状态回填

```json
{
  "event_id": "EVT-STATUS-0001",
  "kind": "ticket_status",
  "effective_at": "2025-10-01T10:00:00",
  "ticket_no": "WO-2025-000040",
  "report_seq": 1,
  "patch": {
    "status": "closed",
    "resolution": "feedback_backfilled",
    "duration_minutes": 55
  }
}
```

补丁应用到同工单号、同报送序号的所有重复行；每个窗口仍只保留一个主样本。

### 设施台账版本更新

```json
{
  "event_id": "EVT-LEDGER-0001",
  "kind": "ledger_version",
  "effective_at": "2025-05-02T07:23:30",
  "facility_id": "FAC-003",
  "new_version": {
    "version": 2,
    "effective_from": "2025-05-02T07:23:30",
    "effective_to": null,
    "building_id": "BLD-C",
    "room_no": "C-0103",
    "facility_type": "fire_system",
    "maintenance_cycle_days": 45,
    "maintenance_records": []
  }
}
```

应用事件时，旧版本的 `effective_to` 会截断到新版本生效点，因此旧窗口不会跨过楼栋归属变更或维保周期变更。

## 受影响闭包与增量范围

一次重算先由事件定位受影响设施：

- `ticket_status`：事件指定工单当前所属设施。
- `ledger_version`：事件中的设施。

再对目标状态中的所有事件一次性求值，并重算这些设施的窗口和主记录。报告中区分：

- `direct_sample_ids`：重算前后内容哈希实际变化的样本，包括新增、修改和删除。
- `order_induced_sample_ids`：本身哈希未变，但因全量稳定重排导致绝对序位变化的样本。
- `closure_sample_ids`：上述两类并集。
- `regenerated_sample_ids`：闭包中真正重新写入的内容变化样本；未被删除的未变样本直接复用旧记录。
- `removed_sample_ids`：因窗口重切或主记录切换而不再存在的旧样本。
- `facility_to_buildings` / `affected_buildings`：设施到楼栋的依赖映射。
- `hash_changes`：逐项列出 `before_hash`、`after_hash`、变化类型及前后序位。
- `commit_batches`：按受影响设施列出的检查点提交批次、候选数、变化数和删除数。

未进入闭包的样本保持原内容哈希；若其绝对序位因排序牵连变化，会明确进入 `order_induced_sample_ids`，避免把“顺序改变”误报成“内容重算”。

## 批次统计

每个报告包含按 `--batch-size` 切分的批次统计：

```text
sample_count                 样本数
time_span                    最早/最晚报修时间
window_span                  最早窗口开始/最晚窗口结束
covered_facility_count       批次覆盖设施数
total_facility_count         台账设施总数
facility_coverage            覆盖设施数 / 设施总数
cross_window_sample_count    所属设施在本批次出现多个窗口的样本数
multi_window_facility_count  本批次出现多个窗口的设施数
```

## 断点续算

每个受影响设施是一个批处理单元。提交顺序固定为：

1. 原子更新 `checkpoints/recompute_session.json`；
2. 写入 `checkpoints/batches/<session>-<index>.json` 提交单；
3. 更新进度报告。

只有全部单元提交后才写新 revision 状态、训练批次和最终重算报告。中断时当前状态和 `latest.jsonl` 保持旧 revision，不会出现半批次。

`--resume` 会校验输入摘要、基础 revision、已应用事件和批次大小，跳过已提交单元，只补算剩余单元。续算完成后重新执行同一稳定排序，因此 `latest.jsonl` 与一次性全量重算逐字节一致。

## 业务错误码

异常工单不会进入批次，也不会改变其他样本的顺序和哈希。错误按工单号、报送序号和来源行稳定排序写入报告。

| 错误码 | 含义 |
| --- | --- |
| `E_INVALID_TICKET` | 缺少工单号或报送序号不是正整数 |
| `E_MISSING_TIMESTAMP` | 报修时间缺失或为空 |
| `E_INVALID_TIMESTAMP` | 报修时间不是合法 ISO-8601 |
| `E_FACILITY_NOT_FOUND` | 工单设施编号为空或台账中无对应记录 |
| `E_LEDGER_VERSION_NOT_FOUND` | 报修时间没有适用的台账版本 |
| `E_ZERO_MAINTENANCE_CYCLE` | 维保周期为零 |
| `E_INVALID_MAINTENANCE_CYCLE` | 维保周期不是正整数 |

## 独立校验内容

`verify` 会检查：

- 输入文件与 manifest 摘要一致；
- 基线批次和最终批次逐位匹配独立参考排序器；
- 每个样本的输出哈希匹配独立参考哈希器；
- 基线/最终业务错误码与参考实现一致；
- 当前状态按固定排序键有序、序位连续、每个设施窗口唯一；
- 每个 revision 的直接哈希变化、顺序牵连、重生成和删除集合准确；
- 未变化样本哈希保持不变；
- 输入工单与台账乱序后内容哈希和最终顺序不变；
- 每个批次统计和逐样本追溯轨迹完整；
- 中断后从检查点续算与一次性全量结果逐字节一致。

所有 JSON/JSONL 输出都使用固定字段顺序和稳定序列化，不写入运行时钟，因此相同种子和事件序列可重复比对。
