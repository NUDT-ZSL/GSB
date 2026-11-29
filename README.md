# 剧场时码同步调度核验内核

这是一个只依赖 Python 3 标准库、可离线反复运行的确定性核验内核。它读取主时码发生器工程、控台设备台账和控台上报，输出：

- 逐设备锁定/失锁/重新锁定轨迹及判定依据
- 内部保持时钟相对主时码的累计偏差
- 逐事件、逐设备的触发偏移、时码窗口与超差分类
- 按控台优先级生成的降级切换与续接记录
- 按严重度排序的动作错位风险清单
- 局部修改后的窗口依赖闭包、增量重算及对全量结果的首个分歧定位
- 按设备汇总的锁定率、触发偏移分布和降级次数

样本由固定种子生成并已提交在 `samples/generated/`。运行过程不访问网络，也不需要安装第三方包。

## 快速验收

```bash
python3 --version
python3 -m unittest discover -s tests -v
python3 -m sync_kernel selfcheck --out samples/generated --seed 20261130
```

`selfcheck` 会重新生成样本，执行全量核验、遥测乱序重放、补丁乱序应用及摘要一致性、增量对全量比对和首个分歧定位自测。终端应显示 9 个 `PASS` 和 `selfcheck: PASS`。

也可使用顶层入口：

```bash
python3 main.py selfcheck --out samples/generated --seed 20261130
```

或：

```bash
make test
make selfcheck
```

## 命令行

### 生成确定性样本

```bash
python3 -m sync_kernel generate \
  --out samples/generated \
  --seed 20261130
```

输出：

- `samples/generated/project.json`：主时码工程、设备台账、窗口、节目单和异常声明
- `samples/generated/telemetry.json`：控台心跳、锁定上报、接收/内部时码及触发上报
- `samples/generated/patch-sequence.json`：局部修改序列，包含 revision，可乱序到达

### 全量核验

```bash
python3 -m sync_kernel verify \
  --project samples/generated/project.json \
  --telemetry samples/generated/telemetry.json \
  --out samples/generated/verification-report.json
```

### 增量核验

```bash
python3 -m sync_kernel incremental \
  --project samples/generated/project.json \
  --telemetry samples/generated/telemetry.json \
  --baseline samples/generated/verification-report.json \
  --patches samples/generated/patch-sequence.json \
  --out samples/generated/incremental-report.json
```

若省略 `--baseline`，命令会先做一次全量基线核验。

## 样本设计

样本包含 8 台有效控台和 2 台被拒绝控台：

| 设备 | 类型 | 输入格式 | 超时 | 保持策略 | 用途 |
|---|---|---:|---:|---|---|
| `lx-a` | 灯光 | 25 | 420ms | freewheel，内部 30 | 丢码窗内超时失锁 |
| `lx-b` | 灯光 | 25 | 1200ms | freewheel，内部 30 | 超时阈值长于 800ms 丢码窗 |
| `snd-a` | 音响 | 30 | 500ms | freewheel | 正常保持与切换 |
| `snd-b` | 音响 | 29.97 NDF | 700ms | none | 心跳存在但无保持策略 |
| `vid-a` | 视频 | 29.97 DF | 300ms | none | 丢码后立即失锁 |
| `vid-b` | 视频 | 29.97 DF | 900ms | freewheel | 源切换续接错位 |
| `rig-a` | 机械舞台 | 24 | 450ms | freewheel | 超时后仍错误上报锁定 |
| `rig-b` | 机械舞台 | 30 | 1000ms | freewheel | 降级备用控台 |
| `legacy-video` | 视频 | `vendor-x-48` | 500ms | none | 被拒绝：未知格式 |
| `unconfigured-audio` | 音响 | 30 | 缺失 | none | 被拒绝：缺失阈值 |

主时码为 25fps，包含：

- `loss-800ms`：逻辑时刻 5760ms 开始，持续 800ms
- `jump-10f`：逻辑时刻 12000ms 的跳变声明
- `switch-to-b`：逻辑时刻 15520ms 从 `master-a` 切到 `master-b`

样本刻意不把“心跳存在”当作锁定充分条件。例如 `vid-a` 没有保持策略，在 6000ms 虽仍有心跳，但状态为 `UNLOCKED`；`rig-a` 在同一窗口仍上报 `locked`，内核依据最近有效时码和阈值判定其失锁，并标记 `reported_lock_conflict=true`。

## 判定语义

### 时间码与帧率

- 帧率标记先归一为有理数帧率：`25`、`30`、`24`、`23.976`、`29.97ndf`、`29.97df`、`59.94df` 等。
- 非丢帧标签按实际有理数帧率换算；29.97 NDF 的 `01:00:00:00` 表示 108000 个真实帧，而非精确 3600 秒。
- 丢帧标签支持 `29.97df` 和 `59.94df`，分号 `;` 是规范编码；不存在的丢帧标签会被拒绝。
- 25fps 接收后转内部 30fps 时，换算以真实时间而非标签整数直接拼接。
- 输入时码格式与设备声明不一致、标签非法、丢帧标签落在被跳过的帧号上，均产生遥测解析问题，不会中断其他设备。

### 锁定状态

设备有效锁定超时为：

```text
effective_timeout_ms = min(lock_timeout_ms, max_holdover_ms)
```

若未声明 `max_holdover_ms`，则使用 `lock_timeout_ms`。

每个上报时刻按以下证据顺序判定：

1. 收到有效时码且控台未明确上报失锁：`LOCKED`；若上一状态为 `UNLOCKED`，输出 `RELOCKED`。
2. 收到有效时码但控台上报失锁：`UNLOCKED`。
3. 缺少心跳且无有效时码：`UNLOCKED`。
4. 从未收到有效时码：`UNLOCKED`。
5. `当前逻辑时刻 - 最近有效时码逻辑时刻 > 有效超时`：`UNLOCKED`，原因 `LOCK_TIMEOUT_EXCEEDED`。
6. 控台明确上报失锁：`UNLOCKED`，原因 `CONSOLE_REPORTED_UNLOCKED`。
7. 无保持策略：`UNLOCKED`，原因 `TIMECODE_LOST_NO_HOLDOVER`。
8. 有声明保持策略且在阈值内：`LOCKED`，原因 `HOLDOVER_WITHIN_TIMEOUT`。

轨迹每行都记录 `threshold_ms`、最近有效时码、最近有效逻辑时刻、距最近有效时码的逻辑时刻差、内部时钟偏差及漂移来源。两个上报点之间的查询以最近一次明确上报为证据；保持状态会按阈值继续推进，已上报失锁不会被心跳“自动改回锁定”。

### 触发偏移

```text
expected_ms =
  event_timecode_elapsed_ms
  - master_start_timecode_elapsed_ms
  + event.device_compensation_ms[device]
  + device.compensation_ms

offset_ms = actual_fired_at_ms - expected_ms
```

`abs(offset_ms) > tolerance_ms` 即超容差。原因分类包括：

- `MISSING_TRIGGER_WHILE_UNLOCKED`
- `MISSING_TRIGGER_REPORT`
- `UNPERCEIVED_LOCK_LOSS`
- `TRIGGER_WHILE_UNLOCKED`
- `INTERNAL_CLOCK_DRIFT`
- `DEGRADATION_CONTINUATION_MISMATCH`
- `OVER_TOLERANCE_OFFSET`
- `ON_TIME`

### 降级续接

- 每个降级组按设备 `priority` 排序，异常时切换到下一台有效控台。
- 续接时码取切换前设备最近有效时码，加有上限的保持经过时间，再编码为目标控台输入格式。
- 若没有历史时码，才回退到主时码逻辑时间。
- 去重键为 `(group_id, anomaly_kind, anomaly_logical_time_ms)`，同一异常不会为同一组重复生成续接。
- 记录包含切换设备、切换时刻、续接时码、目标格式、阈值、最近有效时码和续接依据。

## 样本人工核算

以下是 `seed=20261130` 的关键期望值，可直接在 `verification-report.json` 中核对：

| 核对点 | 期望 |
|---|---|
| 有效/拒绝设备 | 8 / 2 |
| `lx-a` @6200ms | `UNLOCKED`，阈值 420ms，距最近有效时码 450ms |
| `lx-a` @6750ms | `RELOCKED` |
| `lx-b` @6500ms | `LOCKED`，保持阈值 1200ms，距最近有效时码 750ms，累计偏差 33.333ms |
| `vid-a` @6000ms | `UNLOCKED`，原因 `CONSOLE_REPORTED_UNLOCKED` |
| `rig-a` @6500ms | `UNLOCKED`，但上报 `locked`，`reported_lock_conflict=true` |
| `E03/lx-a` | 无触发上报，`MISSING_TRIGGER_WHILE_UNLOCKED` |
| `E03/lx-b` | 偏移 `+68.000ms`，容差 35ms |
| `E03/rig-a` | 偏移 `+110.000ms`，`UNPERCEIVED_LOCK_LOSS` |
| `E04/vid-b` | 偏移 `+220.000ms`，`OVER_TOLERANCE_OFFSET` |
| `E06/vid-b` | 偏移 `+88.000ms`，`DEGRADATION_CONTINUATION_MISMATCH` |
| 触发汇总 | 56 行，45 在容差内，8 超容差，3 缺失 |
| 降级续接 | 12 条，重复续接 0 |
| 风险清单 | 11 条，critical 在前 |

增量补丁：

- revision 2：修改 `E04` 容差，并修改 `E03/lx-b` 的设备级事件补偿
- revision 3：将 `E06` 触发点后移 1 帧并修改容差

依赖闭包为 `W2 -> W3 -> W4 -> W5`，因此只重算 `W2/W3/W4/W5` 的 48 个事件设备行；`W1` 复用基线。与全量重算的 56 行逐字段比较结果一致，`first_divergence=null`。

## 增量重算与乱序

补丁按 `(revision, patch_id)` 排序后应用，与到达顺序无关。相同 revision 下出现不同 patch id 会明确拒绝，避免静默依赖到达顺序。

依赖闭包从以下种子出发：

- 被修改的事件 -> 所属窗口
- 被修改的窗口 -> 窗口本身及依赖它的下游窗口
- 被修改的设备补偿 -> 该设备参与的所有事件窗口
- 受影响窗口 -> 窗口内全部事件/设备行

增量结果以基线行加受影响窗口重算行合并，再与全量结果逐字段比较。比较顺序为触发主时码、事件 ID、设备 ID，首个不一致项输出 `event_id`、`device_id`、`field`、增量值和全量值。

遥测上报和主时码帧按逻辑时刻、序号、内容指纹规范化排序；重复上报按稳定键去重。因此同一工程重放或乱序到达时，锁定轨迹、触发行和摘要保持一致。

## 主要输出字段

| 字段 | 说明 |
|---|---|
| `normalization.field_provenance` | 每个接受设备的字段来源、原值、归一值和说明 |
| `normalization.differences` | 别名归一、数值强制、默认值等差异 |
| `normalization.rejected` | 被拒绝设备及明确原因，不阻塞其他设备 |
| `normalized_project` | 统一同步模型 |
| `master_anomalies` | 显式声明与自动检测合并后的丢失、跳变、源切换 |
| `lock_traces` | 按设备、逻辑时刻排序的状态轨迹 |
| `trigger_offsets` | 逐事件逐设备偏移与分类 |
| `degradation.records` | 降级切换与续接记录 |
| `risks.items` | 按严重度排序的风险清单 |
| `summary.devices` | 每设备锁定率、偏移分布、降级次数 |
| `result_fingerprint` | 规范化报告的 SHA-256 指纹 |

完整输入字段说明见 `docs/SCHEMA.md`。

风险项的 `attribution` 只会取 `UNPERCEIVED_LOCK_LOSS`、`OVER_TOLERANCE_OFFSET`、`DEGRADATION_CONTINUATION_MISMATCH` 三者之一；更细的缺失触发等原因保留在 `evidence.root_cause`。

## 项目结构

```text
sync_kernel/
  timecode.py    帧率、丢帧与有理数时间换算
  model.py       工程/台账归一化、拒绝隔离、异常合并
  telemetry.py   遥测排序、去重与时间码解析
  engine.py      锁定状态机、触发、降级、风险、摘要
  incremental.py 补丁、依赖闭包、增量对全量比较
  generator.py   固定种子样本生成
  cli.py         命令行入口
tests/           标准库 unittest 测试
samples/generated/ 已提交的确定性输入与核验输出
main.py          便捷入口
```

## 边界说明

- 这是联调核验内核与确定性仿真样本，不直接驱动真实控台。
- 状态轨迹的采样点是控台上报；事件查询落在两个上报点之间时，使用最近明确上报并投影保持超时。
- `lock_rate` 定义为状态轨迹中 `LOCKED` 与 `RELOCKED` 样本数除以总样本数。
- 偏移分布使用最近秩法计算 `p50/p95`，时间单位均为毫秒。
