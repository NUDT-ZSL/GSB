# 矿山告警投递核验内核

这是一个仅依赖 Python 3 标准库的本地投递内核，用于复核矿山安全监测分区上的批量拉取、整批确认、重平衡回退、业务消息去重、重复归因和至少一次投递语义。

## 运行

环境要求：Linux/WSL Ubuntu、Python 3.8+，无第三方依赖。

```bash
python3 run_delivery.py
```

默认读取 `samples/messages.json`、`samples/events.json`，输出到 `artifacts/delivery_report/`。也可以显式指定输入和输出：

```bash
python3 run_delivery.py \
  --messages samples/messages.json \
  --events samples/events_permuted.json \
  --output-dir artifacts/permuted_report
```

`--fail-on-semantic-error` 会让至少一次核验失败时返回码为 2；默认仍返回 0，便于生成评审材料。

运行测试：

```bash
python3 -m unittest discover -s tests -v
```

## 输入格式

### 分区消息流

推荐使用 `partitions` 对象；同一分区的消息必须按位点严格递增排列：

```json
{
  "partitions": {
    "P0": [
      {
        "partition": "P0",
        "offset": 0,
        "message_id": "GAS-001",
        "business_time": "2026-12-01T08:00:00+08:00",
        "monitor_type": "gas_overflow"
      }
    ]
  }
}
```

也支持 `{"messages": [...]}` 或直接数组。`partition`、`offset`、`message_id`、`business_time`、`monitor_type` 均必填。`business_time` 可为 ISO-8601 字符串或数字逻辑时刻；一次运行内建议使用同一种时间表示。

### 消费者事件

```json
{
  "events": [
    {
      "logical_time": "2026-12-01T09:00:00+08:00",
      "consumer_id": "duty-a",
      "group_id": "duty-group",
      "partition": "P0",
      "fetch_start": 0,
      "fetch_end": 1,
      "result": "ack_success"
    }
  ]
}
```

- `fetch_start`/`fetch_end` 为闭区间，即 `[start, end]` 内的位点均属于该批。
- `result` 支持 `ack_success`、`ack_lost`、`rebalance`，也接受 `确认成功`、`确认丢失`、`重平衡` 等别名。
- `group_id` 可省略，默认为 `default-group`。
- `rebalance` 事件的拉取窗口可为 `null`；如提供，则校验为非负整数且 `start <= end`。
- 事件按规范化逻辑时刻排序，与文件中的排列无关。逻辑时刻相同的并列事件再按分区、组、消费者、结果和窗口确定性排序。

## 状态机语义

- 每个 `(group_id, consumer_id, partition)` 独立维护已确认位点和当前窗口。
- 拉取必须满足 `fetch_start > confirmed_offset`，否则记录 `E_FETCH_BEHIND_COMMITTED` 并跳过该事件。
- `ack_lost` 不推进位点，保留窗口和整批未确认消息，供后续拉取重投。
- `ack_success` 只有在从当前已确认位点到本批结束之间的已知消息均已实际投递后才推进位点；否则不跨越未确认前缀，并记录 `ack_success_blocked` 及缺失位点。
- `rebalance` 作废该消费者当前窗口，将其已确认位点回退到此分区上同组已知成员的最小已确认位点。回退还会丢弃旧位点覆盖，防止后续凭回退前的历史投递越过未重投前缀。报告保留回退前/后位点、成员位点快照、被作废窗口、丢弃的覆盖位点和受影响的未确认消息 ID。
- 同一 `message_id` 仅首次到达交给处置逻辑，后续到达均为重复。重复类型分为 `same_offset_redelivery`（同分区同一位点重投）和 `same_id_different_offset`（不同位点的同 ID 消息）。

## 重复归因

每次重复到达单独归因：

1. 此前到达所在批次最终为 `ack_lost`，且其后未被成功确认覆盖，记为 `ack_lost`。
2. 此前到达之后、本次重复之前，该消费者发生过重平衡，且该消息属于回退后的未确认集合，记为 `rebalance`。
3. 两类候选同时存在时，按触发事件的逻辑时刻取最近一次；同一时刻再按规范事件顺序确定。
4. 无因果候选时记为 `manual_review`，并附上该业务 ID 的投递、批次确认和重平衡轨迹。

## 输出

`--output-dir` 下生成：

- `report.json`：汇总、分区最终位点、位点推进序列、批次、重平衡证据、重复清单和核验结果。
- `duplicate_messages.json`：按分区、业务消息 ID 排序的重复汇总；每个 ID 保留全部到达明细、批次号、消费者及逐次归因。
- `offset_progress.json`：精简推进序列和完整推进证据。
- `at_least_once.json`：丢失消息、逐业务 ID 接纳次数和“未投递不得确认”断言结果。

`report.json` 的关键字段：

```text
summary
  effective_message_id_count / duplicate_arrival_count / lost_message_id_count
  attribution_counts.{ack_lost,rebalance,manual_review}
partition_final_offsets.<partition>.final_confirmed_offset
offset_progress_sequence[]
rebalances[]
batches[]
duplicate_messages[]
at_least_once.lost_messages[]
at_least_once.assertion
```

每个分区同时报告 `by_consumer` 明细；`final_confirmed_offset` 取该分区所有已出现消费者的最大已确认位点，避免查看单一回退消费者时低估其他成员的推进证据。

## 业务错误码

| 错误码 | 含义 |
| --- | --- |
| `E_MESSAGES_SCHEMA` / `E_MESSAGE_SCHEMA` | 消息文档或消息字段非法 |
| `E_MESSAGE_TIME` | 消息业务时刻无法解析 |
| `E_OFFSET_NOT_MONOTONIC` | 分区消息位点未严格递增，跳过该消息 |
| `E_EVENTS_SCHEMA` / `E_EVENT_SCHEMA` | 事件文档或事件字段非法 |
| `E_EVENT_TIME` | 事件逻辑时刻无法解析 |
| `E_EVENT_RESULT` | 未知确认/重平衡结果 |
| `E_OFFSET_RANGE` | 拉取窗口非法 |
| `E_PARTITION_MISMATCH` | 事件分区不在消息流中 |
| `E_FETCH_BEHIND_COMMITTED` | 拉取起点未落在已确认位点之后，跳过该事件 |

非法事件写入 `input_errors` 后跳过，不影响其他事件继续推演。

## 样例预期

`samples/events.json` 覆盖确认丢失、重平衡回退、两类原因同时成立、同 ID 跨位点、人工核查、未投递前缀阻断和真实丢失：

- `P0` 最终确认位点 `6`，`P1` 最终确认位点 `3`。
- 有效业务消息 ID `12`，重复到达 `10` 次。
- 归因计数：确认丢失 `3`，重平衡 `3`，待人工核查 `4`。
- 丢失消息为 `ROOF-003`，最后位点 `P0:7`。
- 一次 `ack_success` 试图从位点 `6` 直接确认到位点 `9`，因位点 `7` 未投递而被阻断；最终核验 `status=fail`（存在丢失），但“未投递不得确认”断言为 `PASS`。

`samples/events_permuted.json` 与基础样例事件相同、排列不同；两者生成的位点推进序列、重复清单、归因、最终位点和至少一次核验结果完全一致。
