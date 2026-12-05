# HTTP/2 两级发送窗口离线复算

本目录是一个只依赖 Python 3 标准库的离线工程，用于复算边缘代理向下游客户端发送历史地图瓦片时的连接级/流级发送窗口、帧排程和队首阻塞。

## 快速开始

在仓库根目录执行：

```bash
# 一次完成生成、主实现重放、独立参考核验、阻塞归因和逐流诊断
python3 -m h2_window demo --seed 42 --events 72 --out-dir artifacts/h2_window/seed_42

# 从已有事件流重放
python3 -m h2_window replay --events artifacts/h2_window/seed_42/events.jsonl --out-dir /tmp/replay

# 独立参考实现逐事件核验
python3 -m h2_window verify --events examples/settings_recalc.jsonl --out /tmp/settings_verify.json

# 按流和逻辑时刻区间检索
python3 -m h2_window diagnose \
  --ledger artifacts/h2_window/seed_42/ledger.jsonl \
  --blocking artifacts/h2_window/seed_42/blocking.json \
  --stream-id 9 --from-time 20 --to-time 40 \
  --out /tmp/stream9.json

# 全部标准库测试
python3 -m unittest discover -s tests -v
```

固定种子 `42`、72 个事件的事件流 SHA-256 为：

```
b86eadf65da8b9d722f2ede2bca2058d51f094ea6898098aec7e75c17c4a391e
```

## 代码结构

- `events.py`：JSONL 装载、字段规范化、流生命周期与协议上限校验。
- `core.py`：主窗口内核、严格优先级排程、逐事件账目、SETTINGS 重算和阻塞归因。
- `reference.py`：不调用主内核窗口/排程函数的第二套实现，并生成逐事件差异报告。
- `generator.py`：由 `random.Random(seed)` 驱动的确定性事件生成器。
- `diagnostics.py`：根据导出的流水账按流、时间区间检索窗口与竞争流。
- `pipeline.py`、`cli.py`：产物写入与命令行入口。
- `tests/`：业务码、窗口、排程、SETTINGS、队首阻塞、生成确定性和参考核验测试。
- `examples/`：可手工核对的两组构造样本。

## 事件模型

事件流是 UTF-8 JSONL，一行一个对象。逻辑时间字段为 `time`（也接受 `timestamp` / `logical_time`），同一逻辑时刻允许多个事件，时间必须非递减。

```json
{"seq":1,"time":0,"type":"SETTINGS","initial_window_size":65535,"max_frame_size":16384}
{"seq":2,"time":1,"type":"HEADERS","stream_id":1,"priority":{"weight":256}}
{"seq":3,"time":2,"type":"DATA","stream_id":1,"length":200000}
{"seq":4,"time":3,"type":"WINDOW_UPDATE","stream_id":0,"increment":65535}
{"seq":5,"time":4,"type":"PRIORITY","stream_id":3,"priority":{"weight":128}}
{"seq":6,"time":5,"type":"RST_STREAM","stream_id":3}
```

字段说明：

- `HEADERS`：建立流，初始发送窗口取当前 `SETTINGS_INITIAL_WINDOW_SIZE`；可带 `priority.weight`（1..256）。
- `DATA`：把 `length` 字节瓦片响应体放入该流待发队列，随后按窗口排程。实际发出的帧长才扣减窗口；`length=0` 为合法的空帧事件，不产生发送帧。
- `WINDOW_UPDATE`：`stream_id=0` 更新连接窗口，正流标识更新对应流窗口；`increment` 必须为正。
- `SETTINGS`：支持 `initial_window_size` 和 `max_frame_size`，可平铺或放在 `settings` 对象内。
- `RST_STREAM`：关闭流并丢弃其待发队列，已关闭流不再参与 SETTINGS 重算。
- `PRIORITY`：重声明流的调度权重。

连接级初始窗口固定为 HTTP/2 默认值 `65535`；流级默认初始窗口同为 `65535`；默认最大帧长为 `16384`。协议上限：

- 任一级窗口不超过 `2^31-1`。
- 最大帧长范围为 `16384..2^24-1`。
- 窗口更新增量不得超过 `2^31-1`，且更新后不得越过窗口上限。

## 复核语义

1. 每个事件先应用控制变化（建流、入队、窗口更新、SETTINGS、RST、优先级），再对所有有积压的开放流执行排程。
2. 调度顺序为优先级权重降序，权重相同时流标识升序；这是确定性的严格优先级，因此大队列高优流可以持续占满连接窗口，正好用于复现题述卡顿。
3. 单帧长度：

   ```text
   min(待发字节, 流发送窗口, 连接发送窗口, 最大帧长)
   ```

4. `SETTINGS_INITIAL_WINDOW_SIZE` 变化时：

   ```text
   新流窗口 = clamp(旧流窗口 + (新初始窗口 - 旧初始窗口), 0, 2^31-1)
   ```

   差异清单记录 `before`、`after`、`requested_delta`、`applied_delta`、是否截断及截断原因。关闭流不参与。
5. `unemitted_frames = ceil(待发字节 / 当前最大帧长)`。阻塞原因：
   - `stream_window`：流级窗口不足。
   - `connection_window`：连接级窗口不足。
   - `both`：两级窗口均不足。
6. 阻塞 episode 记录进入时刻、退出时刻、持续时长、原因集合和当时快照。连接窗口竞争排序优先使用“本次连接窗口更新以来实际消耗字节”，其次按优先级、待发字节和流标识确定性排序。
7. 授权审计按流累计初始窗口、窗口更新和 SETTINGS 正向实际增量，逐事件核对 `sent_total <= granted_total`，并同时核对连接级总量。

## 稳定业务码

| 业务码 | 含义 |
| --- | --- |
| `E_MISSING_FIELD` | 必填字段缺失 |
| `E_INVALID_TYPE` | 字段类型错误 |
| `E_INVALID_TIME` / `E_TIME_REGRESSION` | 时间非法或倒退 |
| `E_UNKNOWN_EVENT` | 不支持的事件类型 |
| `E_JSON_PARSE` | JSON/JSONL 解析失败 |
| `E_IO` | 本地文件读写失败 |
| `E_INVALID_STREAM_ID` | 流标识非法或 HEADERS 使用 0 |
| `E_DUPLICATE_STREAM` / `E_DUPLICATE_SEQUENCE` | 重复建流或重复序号 |
| `E_STREAM_UNKNOWN` | 事件引用了尚未由 HEADERS 建立的流 |
| `E_STREAM_CLOSED` | 事件引用了已 RST 的流 |
| `E_NON_POSITIVE_INCREMENT` | 窗口更新增量非正 |
| `E_WINDOW_OVERFLOW` | 更新/重算后窗口超过协议上限 |
| `E_PROTOCOL_LIMIT` | SETTINGS 或长度越过协议边界 |
| `E_INVALID_SETTINGS` / `E_CONFLICTING_VALUE` | SETTINGS 结构错误或值冲突 |
| `E_INVALID_LENGTH` | DATA 载荷长度非法 |
| `E_INVALID_PRIORITY` | 优先级权重/依赖非法 |
| `E_AUTHORIZATION_VIOLATION` | 发送量超过累计授权 |
| `E_INVALID_ARGUMENT` | CLI 或诊断参数非法 |

装载器会在任何窗口推进前完成字段、流生命周期和 SETTINGS 上限校验；状态相关的窗口溢出在进入窗口推进前同样返回稳定业务码。

## 产物

`demo` / `replay` 写入：

- `events.jsonl`：固定种子事件流。
- `ledger.jsonl`：每个源事件一条两级窗口快照、来源事件/流、发送帧、未发帧数、受限级别、竞争排序和授权累计。
- `schedule.jsonl`：实际发送帧记录与每个阻塞点记录。
- `window_catalog.json`：最终两级窗口目录及每个事件的窗口时间线。
- `blocking.json`：阻塞 episode、原因计数及按原因的竞争流排序。
- `authorization.json`：连接级和逐流授权审计。
- `verification.json`：主实现与独立参考实现逐事件差异、差异原因和授权核验。
- `diagnostics.json`：逐流、全时间范围的诊断视图。
- `summary.json`：事件数、帧数、发送字节、阻塞 episode 和最终窗口概览。

已生成的固定种子产物位于 `artifacts/h2_window/seed_42/`。`verification.json` 中 `ok=true`、`mismatch_count=0`、`authorization.ok=true`。

## 构造样本

- `examples/settings_recalc.jsonl`：验证旧初始窗口 100 到新初始窗口 200 的差量、关闭流排除、随后降到 5 时的零下限截断。
- `examples/head_of_line.jsonl`：流 1 以权重 256 耗尽连接窗口，低优流 3 在连接窗口为 0 时进入阻塞，归因和主要竞争流为流 1；连接窗口补充后流 3 发出并退出阻塞。
