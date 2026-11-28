# 工程文件格式

所有时间均为整数微秒。`platform_time_us` 使用平台时钟；终端本地时钟可含未知偏差。无向链路两端可互换，链路表只存一条无向边。

## manifest.json

```json
{
  "schema_version": "1.0",
  "seed": 20261129,
  "time_unit_us": 1,
  "platform_node_id": "PLATFORM",
  "files": {
    "terminals": "terminals.json",
    "topology": "topology.json",
    "measurements": "measurements.jsonl",
    "events": "events.json",
    "ground_truth": "ground_truth.json"
  }
}
```

`ground_truth.json` 仅供验收报表使用，估计器和 HTTP 查询主路径不依赖真值。

## terminals.json

```json
{
  "schema_version": "1.0",
  "terminals": [
    {
      "terminal_id": "T01",
      "vehicle_type": "baggage_tug",
      "plate": "沪A-G01",
      "home_access_point_id": "AP1",
      "serving_access_point_ids": ["AP1", "AP2"]
    }
  ]
}
```

`serving_access_point_ids` 是终端被允许引用的接入点集合。测量引用其他接入点会产生 `unknown_access_point` 结构错误。

## topology.json

```json
{
  "schema_version": "1.0",
  "time_unit": "microsecond",
  "platform_node_id": "PLATFORM",
  "nodes": ["AP1", "CORE1", "PLATFORM", "T01"],
  "links": [
    {
      "link_id": "WL-T01-AP1",
      "node_a": "T01",
      "node_b": "AP1",
      "kind": "wireless",
      "base_delay_us": 2350.0,
      "capacity_mbps": 54.0
    }
  ]
}
```

路径由终端到当前接入点的无线链路，加上接入点到 `platform_node_id` 的最短基准时延骨干路径组成。`base_delay_us` 是单程基准时延。

## measurements.jsonl

每行一条 JSON：

```json
{
  "message_id": "MSG-T01-0001",
  "terminal_id": "T01",
  "access_point_id": "AP1",
  "t1_terminal_tx_us": 1800000001313651,
  "t2_platform_rx_us": 1800000001187106,
  "t3_platform_tx_us": 1800000001188762,
  "t4_terminal_rx_us": 1800000003667741
}
```

含义：

- `t1_terminal_tx_us`：终端发送请求的终端本地时钟。
- `t2_platform_rx_us`：平台接收请求的平台时钟。
- `t3_platform_tx_us`：平台发送响应的平台时钟。
- `t4_terminal_rx_us`：终端接收响应的终端本地时钟。

计算：

```text
rtt_us      = (t4 - t1) - (t3 - t2)
one_way_us  = rtt_us / 2
bias_us     = ((t4 - t3) - (t2 - t1)) / 2
```

其中 `bias_us` 定义为终端时钟减平台时钟。

解析器按文件行号保留定位信息，并按终端本地发送时钟排序后构建估计序列。以下异常逐条记录，不让整个文件失败：

- `invalid_json`
- `record_not_object`
- `missing_field`
- `non_integer_timestamp`
- `unknown_terminal`
- `unknown_access_point`
- `unroutable_access_point`
- `duplicate_terminal_rx`：同一终端同一 `t4_terminal_rx_us` 出现多次，相关记录均报告。
- `terminal_clock_regression`：同一终端文件顺序中，后一条 `t1_terminal_tx_us` 小于前一条。

## events.json

```json
{
  "schema_version": "1.0",
  "time_clock": "platform",
  "events": [
    {
      "event_id": "EVT-0001",
      "event_type": "handover",
      "terminal_id": "T01",
      "time_us": 1800000028000000,
      "from_access_point_id": "AP1",
      "to_access_point_id": "AP2",
      "affected_link_ids": ["WL-T01-AP1", "WL-T01-AP2"],
      "reason": "cross_ap_handover"
    }
  ]
}
```

事件按 `(time_us, event_id)` 排序。事件位于前后两个测量之间时，下一测量预测前切换过程噪声段；事件当步额外注入切换协方差。

## ground_truth.json

主要字段：

- `clock_jump_events`：真实时钟跳变事件编号、终端、时刻和跳变量。
- `link_anomalies`：真实链路、起止时刻、注入超额时延和原因。
- `samples`：每条测量的真实偏差、真实单向时延、路径基准、注入异常标记、时钟事件和切换暂态标记。

## 异常链路判定

对每个 4 秒窗口：

1. 以 `one_way_observation_us - path_base_us` 作为超额时延。
2. 单终端异常且伴随切换未收敛时，归因为 `clock_bias_unconverged`，主导链路取该终端当前无线链路。
3. 多终端共享路径异常时，在路径-链路关联矩阵上求非负最小二乘，按链路超额大小排序。
4. 连续活跃窗口合并为异常时段，输出 `start_us`、`end_us`、均值/峰值超额、主导链路、完整归因顺序和受影响终端。

## SQLite 精确续算

`terminal_runtime.state_json` 和每条估计的 `state_json` 保存：

- 状态 `[bias, one_way]`
- 完整二维协方差
- 最后处理/接受序号
- 最后平台时刻和路径基准
- 分段、跳变轮次、未收敛段编号
- 最近滑窗新息

浮点值使用 `float.hex()`，恢复时使用 `float.fromhex()`，因此已保存结果不因 JSON 十进制往返而改变。续算只处理 `measurements.processed = 0` 的行，不重写已有估计。
