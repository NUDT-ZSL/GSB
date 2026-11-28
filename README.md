# 政务云推理分片调度内核

这是一个仅使用 Python 标准库、可离线确定性重跑的本地内核，覆盖：

- 分片依赖图解析、类型校验、稳定拓扑序；
- GPU / NPU / CPU 混编设备上的显存、类型、算力容量约束放置；
- 跨设备 / 跨机架张量传输字节、传输时间、请求期限与瓶颈核算；
- 设备故障 / 扩容事件后的依赖闭包增量重放置；
- 增量结果与全量重放置的逐分片比对；
- 反向拓扑遍历的独立参考放置器与逐分片核对；
- 同一时刻故障优先于扩容的确定性事件排序、每步占用快照；
- 统一 CLI、结构化 JSON、业务错误码和确定性样例生成。

运行时不需要安装任何第三方包。

## 快速开始

```bash
cd /path/to/uid42a8691e-default-543
python3 --version                 # Python 3.10+

./govcloud-kernel generate        # 生成 examples 输入和 expected 结果
./govcloud-kernel run-all         # 执行完整验收链
python3 -m unittest discover -v   # 运行标准库测试
```

也可以使用模块入口：

```bash
python3 -m govcloud_kernel run-all --compact
```

所有子命令默认读取 `examples/project.json`、`examples/devices.json`、
`examples/events.json`，因此生成样例后可直接运行：

```bash
./govcloud-kernel parse
./govcloud-kernel place
./govcloud-kernel transfer
./govcloud-kernel replan
./govcloud-kernel compare
./govcloud-kernel verify
```

`generate` 会写出：

```text
examples/
  project.json
  devices.json
  events.json
  expected/
    parse.json
    placement.json
    transfer.json
    incremental-replan.json
    full-comparison.json
    independent-verify.json
    run-all.json
```

输入文件和期望输出均由本实现确定性生成，不依赖外部服务、时钟或数据集。

## CLI

| 子命令 | 作用 |
| --- | --- |
| `parse` | 校验工程、构建分片图、输出拓扑序和资源需求清单 |
| `place` | 在设备台账约束下放置全部分片，输出设备账目和选择依据 |
| `transfer` | 核算每条依赖边、每个请求的传输代价、期限和瓶颈 |
| `replan` | 按事件序列做增量重放置，输出移动分片、原位分片和每步快照 |
| `compare` | 逐分片比较增量结果与全量重放置，输出首个差异及依赖边取值 |
| `verify` | 独立反向拓扑核对放置可行性、逐边字节和参考放置收益 |
| `run-all` | 串行执行上述流程并输出验收检查摘要 |
| `generate` | 生成确定性工程、设备、事件和样例输出 |

别名：`incremental-replan` / `incremental`、`full-compare` / `compare-full`、
`independent-verify` / `reference`。

常用参数：

```bash
./govcloud-kernel parse --project my-project.json --out parse-result.json
./govcloud-kernel place --project p.json --devices d.json --compact
./govcloud-kernel transfer --placement placement.json
./govcloud-kernel replan --events events.json --placement placement.json
./govcloud-kernel compare --events events.json
./govcloud-kernel verify --placement placement.json
```

如果 `transfer`、`replan`、`compare` 或 `verify` 没有给 `--placement`，
会先执行主放置。所有命令可用 `--out FILE` 额外落盘，用 `--compact` 输出单行 JSON。

## 数据契约

数值单位约定：显存 / 参数字节为 bytes，时间为 ms，带宽为 bytes/s，
计算量为相对算力单位，设备 `compute_weight` 越大表示越快。

### 工程 `project.json`

```json
{
  "schema_version": "1.0",
  "project_id": "gov-inference-demo",
  "requests": [
    {
      "request_id": "req-1",
      "service_ids": ["license-ocr"],
      "arrival_ms": 0,
      "deadline_ms": 12
    }
  ],
  "services": [
    {
      "service_id": "license-ocr",
      "display_name": "证照识别",
      "request_id": "req-1",
      "rack_affinity": "rack-b"
    }
  ],
  "shards": [
    {
      "shard_id": "ocr-preprocess",
      "service_id": "license-ocr",
      "predecessors": [],
      "param_bytes": 402653184,
      "compute": 18,
      "input_shape": [1, 3, 1024, 1024],
      "output_shape": [1, 3, 1024, 1024],
      "dtype_bytes": 4,
      "compatible_device_types": ["cpu", "gpu"]
    }
  ]
}
```

校验规则：

- `param_bytes` 必须是正整数，否则报 `SHARD_PARAM_BYTES_INVALID`；
- `compute` 必须是正有限数，否则报 `SHARD_COMPUTE_INVALID`；
- `input_shape` / `output_shape` 必须是整数数组，每个维度必须为正整数，
  否则报 `SHARD_TENSOR_SHAPE_INVALID`；
- `dtype_bytes` 必须是正整数；
- 分片 ID、服务 ID、请求 ID 必须唯一；
- 前驱必须存在，否则报 `GRAPH_PREDECESSOR_MISSING`；
- 自依赖和环报 `GRAPH_SELF_DEPENDENCY` / `GRAPH_CYCLE`。

错误码中的 `shard_id` 始终指向首个可定位的问题分片。

### 设备台账 `devices.json`

```json
{
  "racks": [
    {
      "rack_id": "rack-b",
      "inter_rack_bandwidth_bytes_per_second": 1800000000
    }
  ],
  "devices": [
    {
      "device_id": "gpu-b1",
      "rack_id": "rack-b",
      "device_type": "gpu",
      "memory_bytes": 6442450944,
      "compute_weight": 4.2,
      "compute_capacity": 600,
      "bandwidth_bytes_per_second": 12000000000,
      "active": true
    }
  ]
}
```

约束：

- 分片只能落到 `compatible_device_types` 包含设备类型的活跃设备；
- 设备显存累加不得超过 `memory_bytes`；
- 加权算力负载为 `sum(shard.compute / device.compute_weight)`；
- 若设备提供 `compute_capacity`，加权负载不得超过该值；
- 所有设备账目在结果中逐设备给出。

### 事件 `events.json`

```json
{
  "scenario_id": "ocr-gpu-failure-and-npu-expansion",
  "events": [
    {
      "event_id": "fail-gpu",
      "at_ms": 120,
      "type": "failure",
      "device_id": "gpu-b1"
    },
    {
      "event_id": "add-npu",
      "at_ms": 120,
      "type": "expansion",
      "device": {
        "device_id": "npu-b2",
        "rack_id": "rack-b",
        "device_type": "npu",
        "memory_bytes": 8589934592,
        "compute_weight": 5.5,
        "compute_capacity": 650,
        "bandwidth_bytes_per_second": 12000000000
      }
    }
  ]
}
```

扩容事件也可以限定范围：

- `service_id`：只考虑该服务的兼容分片；
- `shard_ids`：只考虑显式列出的分片。

没有显式范围时，扩容会影响“设备类型兼容且服务机架亲和为该设备机架”的分片。

## 内核语义

### 1. 分片图

使用确定性 Kahn 算法，队列键为 `(service_id, shard_id)`。输出全局拓扑序、
每个分片的前驱 / 后继、输入输出张量形状、输出张量字节数和资源需求。

### 2. 主放置

主放置按稳定拓扑序逐分片选择设备，硬约束是：

```text
设备活跃
AND 设备类型兼容
AND 显存累加 <= 设备显存
AND 加权算力累加 <= compute_capacity（若给出）
```

候选排序键为：

```text
(
  已放置依赖边的增量传输时间,
  跨机架字节,
  服务机架亲和失配,
  放置后显存占比,
  放置后加权算力占比,
  device_id
)
```

若拓扑贪心无法完成，则按分片 `compute` 从小到大重试所有分片，仍失败则进入
同样计算量升序的确定性回溯。结果中的 `fallback_used`、`fallback_order` 和每分片
`fallback_index` 会记录该过程。

每个分片的 `shard_rationales` 保留：

- 最终设备与决策方法；
- 硬约束检查值；
- 所有候选设备及拒绝原因；
- 与该分片已放置邻居之间的增量传输字节 / 时间；
- 排序键和可用候选数量。

### 3. 传输核算

依赖边传输字节取前驱分片的输出张量：

```text
output_tensor_bytes =
    dtype_bytes * product(output_shape)
```

- 同一设备：网络传输字节和时间均为 0；
- 同机架跨设备：带宽取两端设备带宽较小值；
- 跨机架：带宽再与两端机架 `inter_rack_bandwidth_bytes_per_second` 取最小值。

```text
transfer_time_ms = transferred_bytes / bandwidth_bytes_per_second * 1000
```

逐请求汇总全部依赖边。`deadline_satisfied` 的比较基准是网络张量传输时间，
结果中通过 `deadline_basis` 明确标注。

瓶颈定义：

- 设备 `incident_bytes`：每条跨设备边同时计入源、目标设备的 incident 字节；
- 机架 `incident_bytes`：同机架边计一次，跨机架边计入两端机架；
- `bottleneck_device` / `bottleneck_rack` 取 incident 字节最大者，平局按 ID 排序。

### 4. 增量重放置

事件按以下键稳定排序：

```text
(at_ms, failure=0 / expansion=1, 输入序号, event_id)
```

因此同一时刻同时存在故障和扩容时，一定先处理全部故障，再处理扩容。

受影响分片：

- 故障：当前落在故障设备上的分片作为种子；
- 扩容：类型兼容且机架亲和匹配的分片，或事件显式给出的服务 / 分片；
- 种子再沿有向依赖双向闭包扩展到前驱和后继。

只重新放置受影响集合；其余分片作为 frozen 放置，设备不得改变。每次事件后输出：

- 事件处理顺序和排序原因；
- `seed_shards`、`affected_shards`、`affected_edges`；
- `moved_shards`、`unchanged_shards`、`unaffected_shards`；
- 每设备显存 / 算力快照；
- 本次重算的边 ID 和复用缓存的边 ID。

传输缓存只重算“与受影响分片相连”的边，其余边沿用上一步记录。

### 5. 全量比对

最终设备状态上从空放置开始执行全量重放置，并与增量结果按稳定拓扑序逐分片比较。

若存在差异，`first_mismatch` 包含：

- 首个不一致分片及拓扑位置；
- 增量 / 全量设备 ID；
- 该分片所有前驱和后继依赖边；
- 每条边在两种结果下的源设备、目标设备、机架、传输字节、跨机架标记和传输时间。

### 6. 独立参考器

参考器使用与主流程相反的 `reverse_topological` 遍历，独立计算：

- 每分片设备存在性、活跃性、类型兼容、聚合显存和聚合算力；
- 每条依赖边的张量字节、跨设备 / 跨机架带宽和传输时间；
- 主放置报告值与独立值的逐边一致性。

参考放置器使用不同候选排序（优先到已放置后继的传输字节，再机架亲和、剩余显存），
并输出主放置到参考放置的总传输字节、节省字节、百分比和 `improved` 标记。
若参考遍历得到的结果更差，`saved_bytes` 会为负且 `improved=false`；
这样不会把独立核对结果伪装成优化收益。

## 输出与错误

成功输出外层：

```json
{
  "ok": true,
  "schema_version": "1.0",
  "command": "place",
  "exit_code": 0,
  "data": {}
}
```

失败输出外层：

```json
{
  "ok": false,
  "schema_version": "1.0",
  "command": "parse",
  "exit_code": 2,
  "business_code": "GRAPH_CYCLE",
  "error": {
    "code": "GRAPH_CYCLE",
    "message": "shard dependency graph contains a cycle involving shard-x",
    "shard_id": "shard-x",
    "details": {
      "cycle": ["shard-x", "shard-y", "shard-x"]
    }
  }
}
```

退出码：

| 退出码 | 含义 |
| --- | --- |
| `0` | 命令成功 |
| `1` | 未预期内部错误 |
| `2` | 输入、CLI 参数或业务类型校验失败 |
| `3` | 放置 / 重放置不可行，或独立核对发现主放置不可行 |
| `5` | `run-all` 的验收检查未全部通过（结果仍完整输出） |

主要业务错误码：

- 输入：`INPUT_FILE_NOT_FOUND`、`INPUT_JSON_INVALID`、`CLI_ARGUMENT_INVALID`；
- 分片：`SHARD_PARAM_BYTES_INVALID`、`SHARD_COMPUTE_INVALID`、
  `SHARD_TENSOR_SHAPE_INVALID`、`SHARD_DTYPE_BYTES_INVALID`、
  `SHARD_DUPLICATE`、`SHARD_SERVICE_UNKNOWN`；
- 图：`GRAPH_PREDECESSOR_MISSING`、`GRAPH_SELF_DEPENDENCY`、`GRAPH_CYCLE`；
- 设备：`DEVICE_MEMORY_INVALID`、`DEVICE_COMPUTE_WEIGHT_INVALID`、
  `DEVICE_BANDWIDTH_INVALID`、`DEVICE_DUPLICATE`；
- 放置：`PLACEMENT_INFEASIBLE`、`PLACEMENT_MEMORY_OVERFLOW`、
  `PLACEMENT_COMPUTE_OVERFLOW`、`PLACEMENT_DEVICE_INCOMPATIBLE`；
- 事件：`EVENT_TYPE_INVALID`、`EVENT_TIME_INVALID`、`EVENT_DEVICE_UNKNOWN`、
  `REPLAN_INFEASIBLE`；
- 核对：`PLACEMENT_INPUT_INVALID`、`PLACEMENT_DEVICE_UNKNOWN`。

`compare` 在找到差异时仍以 0 退出，因为输入和比较本身成功；差异通过
`identical`、`first_mismatch` 和 `differences` 报告。`verify` 在主放置不可行时
输出完整逐分片依据并以 3 退出。

## 样例验收结果

确定性样例包含 3 个推理服务、14 个分片、11 条依赖边、9 台初始设备。

```text
分片数             14
依赖边             11
主放置方法         topological_greedy
初始总传输字节     3,539,040
初始跨机架边       0
事件               120ms 故障 gpu-b1，120ms 扩容 npu-b2
事件顺序           故障优先，再扩容
增量/全量放置      完全一致
增量/全量请求代价  完全一致
独立参考核对       14/14 分片可行
重放一致性         通过（run-all 记录 SHA-256）
```

`examples/expected/run-all.json` 中的 `acceptance.checks` 是机器可读验收摘要。

## 源码结构

```text
govcloud_kernel/
  cli.py          命令行与 JSON 外层
  generator.py    确定性样例生成
  loaders.py      工程 / 设备校验和归一化
  graph.py        拓扑序、环检测、依赖闭包
  placement.py    约束放置、回退、设备账目
  network.py      链路带宽计算
  transfer.py     边 / 请求 / 瓶颈核算
  replan.py       事件排序、增量重放置、全量比对
  reference.py    独立反向拓扑核对器
tests/test_kernel.py
```
