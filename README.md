# 牧场饲喂链路离线分析

本仓库提供一个仅依赖 Python 3 标准库的确定性离线分析管线。它从固定种子
生成个体识别、饲喂事件、链路探测、设备心跳与拓扑登记数据，计算逐事件端到端
时延、丢包率和可用带宽，判定链路状态，归因网络中断、设备故障或数据异常，
传播受影响个体/圈舍/投喂批次，并把结果写入可回查的 SQLite 快照。

## 快速开始

```bash
python3 main.py
```

首次执行会在当前工作区生成：

- `topology.json`：拓扑与设备登记表，含故意注入的冲突条目。
- `samples/identity_records.jsonl`
- `samples/feeding_events.jsonl`
- `samples/probe_samples.jsonl`
- `samples/device_heartbeats.jsonl`
- `ranch_snapshot.sqlite`：分析结果快照。
- `snapshot_manifest.json`：输入文件、快照哈希、表行数和汇总指标。

重复执行同一命令会复用已有输入，并覆盖生成相同字节的 SQLite 快照。需要重新
生成固定种子样本时：

```bash
python3 main.py run --regenerate
```

常用入口：

```bash
python3 main.py generate --seed 20261203
python3 main.py analyze
python3 main.py verify
python3 sample_generator.py --topology topology.json --samples-dir samples
python3 -m unittest discover -v
```

## 逻辑时刻与输入

逻辑时刻使用整数 tick，`1 tick = 1 分钟`。探测每 5 tick 一次；同一链路在同一
逻辑时刻可有多条采样，所有聚合都先按 `sample_id` 排序，因此结果与输入行序无关。

事件链路视图按 `(individual_id, barn_id)` 分组，事件按 `started_at, event_id`
排序，写入 `event_chains` 与 `event_chain_events`。

校验不会因单条坏记录终止。所有原始行仍进入快照，问题写入
`validation_issues`，并可定位到文件名、JSON 路径或行号。主要错误码：

| 错误码 | 含义 |
| --- | --- |
| `E_REQUIRED_FIELD` | 必填字段缺失 |
| `E_BAD_TYPE` | 数值或逻辑时刻类型非法 |
| `E_TIME_ORDER` | 事件/识别记录时间戳乱序 |
| `E_BARN_CONFLICT` | 事件、个体或登记的圈舍归属冲突 |
| `E_IDENTITY_MISSING` | 饲喂事件找不到可匹配识别记录 |
| `E_READER_CONFLICT` | 识别记录读卡器归属冲突 |
| `E_BATCH_CONFLICT` | 识别记录与投喂批次不一致 |
| `E_DANGLING_REF` | 拓扑引用缺失或指向不可用实体 |
| `E_DUPLICATE_ID` | 标识重复 |
| `E_TOPOLOGY_CONFLICT` | 事件与拓扑登记关系冲突 |
| `E_BAD_JSON` | JSON 行无法解析 |
| `E_LOW_CONFIDENCE` | 识别置信度低于 0.75 |
| `E_INPUT_MISSING` | 必需输入文件缺失 |

拓扑校验会保留所有登记行，把冲突行标为 `usable = 0`。后续影响传播只使用
`usable = 1` 且圈舍一致的实体；因此冲突登记不会把影响扩散到无关圈舍。

## 逐事件测量

对每个可处理事件：

- 采样窗口：`[started_at - 15, started_at]`，闭区间。
- 丢包率：窗口中 `success = 0` 的样本数 / 总样本数。
- 探测时延：窗口内成功样本 `rtt_ms` 的最近秩 P95。
- 可用带宽：窗口内成功样本 `bandwidth_mbps` 的最近秩 P05。
- 识别延迟：`max(0, started_at - recognized_at) * 60000` 毫秒。
- 端到端时延：识别延迟 + 探测 P95；缺少识别记录或窗口内无成功探测时为
  `NULL`，并通过 `measurement_status` 明确标记。

`event_measurements` 同时记录窗口起点、终点、样本编号和样本数，以及事件时刻
对应链路状态所用的状态窗口范围和触发样本。

## 链路状态

每条链路按逻辑探测桶滚动查看最近 3 个桶：

- 连续失败桶数达到 3，判定 `down`。
- P95 时延达到 180 ms、丢包率达到 25% 或 P05 带宽不超过 8 Mbps，判定
  `degraded`。
- 其他情况为 `normal`。
- 另以 `loss >= 80%` 且 `P95 >= 450 ms` 作为复合中断条件。

每个探测时刻的聚合状态写入 `link_states`；状态变化写入 `link_transitions`，
包含迁移时刻、前后状态、触发样本、触发原因和聚合窗口。首次状态从 `unknown`
开始，因此首时刻会形成一次初始化迁移。

## 故障归因与影响

归因综合以下证据并写入 0 到 1 的确定性分数：

- 链路状态、丢包率、P95 时延和 P05 带宽。
- 读卡器、饲喂器及同圈舍设备的在线心跳缺失时长；阈值 15 tick。
- 识别记录是否存在、字段是否完整、识别时间是否晚于饲喂、圈舍/读卡器/批次
  是否冲突。

输出枚举为 `NETWORK_INTERRUPTION`、`DEVICE_FAILURE`、`DATA_ANOMALY` 或
`NONE`。`event_attributions.evidence_json` 保存完整判定依据，包括各分类分数、
心跳缺口语义、链路窗口和触发样本；摘要字段也单独建列。

影响传播规则：

- 网络故障沿可用链路和同圈舍设备传播。
- 设备故障沿共享故障设备的个体传播。
- 数据异常只保留事件自身圈舍和个体，不采用矛盾识别记录中的圈舍。
- 只有 `usable = 1` 的个体、设备、链路和批次参与传播。

受影响实体写入 `event_affected_entities`，可用以下视图回查：

- `v_event_affected_barns`
- `v_event_affected_individuals`
- `v_event_affected_batches`
- `v_topology_conflicts`：仅列出拓扑 JSON 路径定位的登记冲突。

恢复建议写入 `recovery_recommendations`，排序分数为：

```text
urgency * 100000 + affected_barns * 1000
                  + affected_individuals * 10
                  + affected_batches
```

同分时按事件逻辑时刻和事件编号确定性排序。`v_recovery_queue` 直接返回排序结果。

## SQLite 回查

按事件回查：

```bash
sqlite3 -header -column ranch_snapshot.sqlite "
SELECT event_id, barn_id, started_at, link_state, loss_pct,
       end_to_end_latency_ms, fault_type, confidence, primary_cause
FROM v_event_report
WHERE event_id = 'EVT-B02-002';"
```

按圈舍回查影响：

```bash
sqlite3 -header -column ranch_snapshot.sqlite "
SELECT event_id, fault_type, confidence, individual_id, feed_batch_id
FROM v_barn_affected_individuals
WHERE barn_id = 'B02'
ORDER BY event_id, individual_id;"
```

查看状态迁移：

```bash
sqlite3 -header -column ranch_snapshot.sqlite "
SELECT link_id, logical_time, from_state, to_state,
       trigger_sample_id, reason, window_start, window_end, sample_count
FROM link_transitions
ORDER BY link_id, logical_time;"
```

查看恢复优先级：

```bash
sqlite3 -header -column ranch_snapshot.sqlite "
SELECT rank, event_id, urgency, priority_score, action_code, action
FROM v_recovery_queue
ORDER BY rank;"
```

主要表：

- `feeding_events`、`identity_records`、`probe_samples`、`device_heartbeats`
- `barns`、`devices`、`links`、`individuals`、`feed_batches`
- `event_chains`、`event_chain_events`
- `event_measurements`、`link_states`、`link_transitions`
- `event_attributions`、`event_affected_entities`
- `recovery_recommendations`、`validation_issues`、`summary_metrics`

## 确定性样本场景

默认种子 `20261203` 覆盖：

- B01：tick 80 到 100 的网络抖动、高时延和部分丢包，事件呈降级。
- B02：tick 120 到 150 的链路完全中断，tick 130 进入 `down`，之后恢复。
- B03：tick 125 起读卡器停止心跳，但链路探测正常，归因为设备故障。
- B04：识别记录圈舍冲突、识别时间晚于投喂、识别字段缺失，归因为数据异常。
- 拓扑中额外包含跨圈舍设备、悬空链路/设备引用、跨圈舍个体与批次冲突，
  用于验证冲突剪枝。

## 一致性与验收

`python3 main.py verify` 会执行两次完整生成与分析，比较：

- 拓扑和全部 JSONL 输入字节。
- SQLite 快照 SHA-256。
- `snapshot_manifest.json` 字节。
- 独立逐时刻参考实现重算的链路状态、迁移和事件窗口。
- 故障分类、事件圈舍边界和不可用拓扑行是否泄露到影响清单。

快照构建不写入墙钟时间、随机数、绝对临时路径或依赖输入行序。固定种子、固定
插入顺序、固定 SQLite 页大小和单事务写入保证重复执行结果逐字节一致。
