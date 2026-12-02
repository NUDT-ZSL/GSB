# 时间轮内核设计

## 1. 数据与工作目录

默认工作目录为 `workspace/`：

- `wheel_spec.json`：槽数、刻度分钟数、起始逻辑时刻与初始指针。
- `event_stream.json`：固定种子生成的超限与恢复（取消）事件。
- `manifest.json`：规格、事件流及生成文件的 SHA-256。
- `state.db`：SQLite 状态库，保存指针、各槽活动消息、处理游标、投递与判定轨迹。
- `run_trace.json`：可回放的完整结构化轨迹。
- `run_summary.json`：本次运行摘要。
- `diagnostics.json`：成功时为空诊断，失败时保存 `E_CONFIG` 或 `E_EVENT` 结构。

样本中包含 8 个槽、每槽 5 分钟的刻度、8 条超限告警和 2 条恢复取消事件。样本刻意覆盖：

- 同槽同到期时刻：`ALM-0001` 与 `ALM-0004` 都落在槽 2、t=10。
- 同槽不同圈数：`ALM-0005` 在 t=5 投递；`ALM-0003` 同在槽 1，但 t=5 只递减圈数，t=45 投递。
- 跨圈：`ALM-0003`、`ALM-0008`。
- 取消过滤：`ALM-0004` 在 t=5 被恢复事件取消，t=10 扫描时过滤；`ALM-0002` 在 t=15 取消，t=20 过滤。
- 取消隔离：`ALM-0006` 与 `ALM-0002` 同在槽 4、同到期 t=20，取消前者不影响后者。
- 同刻稳定排序：t=45 同时到期 `ALM-0003`（挂入序号 3）、`ALM-0007`（挂入序号 7）。

## 2. 槽位与圈数公式

设：

- `start` 为起始逻辑时刻。
- `tick` 为刻度分钟数。
- `N` 为槽数。
- `c = (logical_minute - start) / tick` 为挂入时的绝对步号。
- `offset = delay_minutes / tick` 为延迟步数。
- `target = c + offset` 为到期绝对步号。

则：

```text
slot   = target % N
rounds = floor((offset - 1) / N)
due    = logical_minute + delay_minutes
```

圈数表示“挂入后、到期扫描前还会提前经过同槽的次数”，不是绝对步号的商。这样在每次提前经过时递减圈数，首次满足 `rounds == 0` 的扫描恰好就是到期扫描，能保证：

```text
delivery_minute == due_minute
```

以 8 槽、5 分钟刻度为例：

| 告警 | 挂入时刻 | 延迟 | 到期 | target | 槽位 | 圈数 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `ALM-0001` | 0 | 10 | 10 | 2 | 2 | 0 |
| `ALM-0002` | 0 | 20 | 20 | 4 | 4 | 0 |
| `ALM-0003` | 0 | 45 | 45 | 9 | 1 | 1 |
| `ALM-0004` | 0 | 10 | 10 | 2 | 2 | 0 |
| `ALM-0005` | 0 | 5 | 5 | 1 | 1 | 0 |
| `ALM-0006` | 5 | 15 | 20 | 4 | 4 | 0 |
| `ALM-0007` | 20 | 25 | 45 | 9 | 1 | 0 |
| `ALM-0008` | 30 | 55 | 85 | 17 | 1 | 1 |

`ALM-0003` 在 t=5 第一次经过槽 1，圈数从 1 减到 0；t=45 第二次经过槽 1 时投递。
`ALM-0007` 在 t=20 挂入，t=45 才是它挂入后第一次经过槽 1，因此圈数为 0。

## 3. 推进与判定顺序

一次 `advance_to(target)` 可跨多个 tick，但内部严格按每个 tick 的绝对步号递增：

1. 计算唯一后继槽 `step % slots`。
2. 记录推进前指针、当前扫描槽、候选消息。
3. 候选按 `(due_minute, insert_seq)` 升序处理。
4. `CANCELED` 消息输出 `CANCELED_FILTERED` 并从活动槽移除。
5. `rounds > 0` 输出 `ROUNDS_REMAIN`，递减圈数并保留在同一槽。
6. `rounds == 0` 且扫描时刻等于固定到期时刻时输出 `DELIVERED`。
7. 推进指针，再处理下一 tick。

同一逻辑时刻的事件在槽扫描后应用。因此：

- t 时刻到期的告警先投递。
- t 时刻到达的恢复事件不能取消恰在 t 到期的告警。
- t 时刻新挂入的告警从 t 之后的后继槽开始等待。

## 4. 持久化与重启

`state.db` 中的关键状态：

- `meta.current_minute`、`meta.pointer`：最近一次已持久化的逻辑时刻与指针。
- `messages`：每条告警的固定到期时刻、槽位、当前圈数、状态与活动槽标志。
- `processed_events`：已处理事件 ID、类型、时刻与内容指纹；用游标避免重复处理。
- `steps`、`judgments`、`deliveries`、`cancellations`、`insertions`：可回放轨迹。

每个推进段或事件组完成后在同一 SQLite 事务中提交。重启后：

- 已处理事件按 ID 和规范 JSON 指纹跳过；若内容变化则报 `E_EVENT`。
- 未处理事件必须位于持久化逻辑时刻或之后，禁止回填到过去。
- 若新事件恰在持久化时刻，先应用当前时刻事件，再从下一 tick 扫描。
- 首步槽位依据写入 `run_trace.json.resume.slot_basis` 和 `resume.first_step`。

## 5. 校验与错误码

`E_CONFIG`：

- `slots`、`tick_minutes` 不是正整数。
- `start_minute` 不是非负刻度整数倍。
- `initial_pointer` 越界或与起始逻辑时刻不一致。
- SQLite 中旧规格与当前规格不一致。

`E_EVENT`：

- 事件时刻非单调、非刻度整数倍。
- `delay_minutes` 非正整数或非刻度整数倍。
- 事件 ID / 告警 ID 重复。
- 取消事件引用不存在、非先行声明、不同闸站同测点、目标已到期或重复取消。
- 读取状态库时已处理事件缺失或内容指纹变化。

错误同时写入 stderr 与 `workspace/diagnostics.json`，诊断项携带业务码、字段名和事件 ID。

## 6. 验收覆盖

`pytest -q` 覆盖：

- 固定种子文件逐字节复现及 manifest 哈希。
- 手工公式、同槽、多圈、稳定排序与精确到期。
- 跨多 tick 逐槽推进轨迹。
- 取消过滤及与“无取消基线”的逐条一致。
- SQLite 在 t=15 中断后续算与一次性运行逐条一致。
- 中断期间追加新告警/取消事件后的续算一致。
- `E_CONFIG`、`E_EVENT` 的 stderr 与结构化诊断。
- Flask 页面及 JSON API。

