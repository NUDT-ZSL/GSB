# 边缘瓦片一致性哈希重分布预演器

本项目用于在离线环境中预演城市地图边缘节点的增删与权重调整。程序只使用 Python 3 标准库，固定输入下产生的所有输出文件逐字节一致。

核心能力：

- 按 `weight * virtual_nodes_per_weight` 分配虚拟节点，构建 SHA-256 一致性哈希环。
- 逐条计算瓦片请求的顺时针后继虚拟节点与命中节点。
- 推进节点新增、删除和权重调整事件，输出逐请求重映射清单。
- 权重事件只对移动区间内的请求做增量重算，并用独立全量重建逐字段核对。
- 按区域和缩放级别统计缓存亲和命中率、回源放大和节点负载账目。
- 自检虚拟节点数量、摘要唯一性以及二分查找与线性扫描的一致性。
- 按事件序号或请求键查询环状态和完整命中轨迹。

## 快速运行

```bash
# 1. 重新生成固定种子样例（可选，仓库已包含 data/）
python3 generate_fixtures.py

# 2. 构建环并执行完整预演
python3 tile_ring.py \
  --nodes data/nodes.json \
  --requests data/requests.json \
  --events data/events.json \
  --output-dir output

# 也支持位置参数
python3 tile_ring.py data/nodes.json data/requests.json data/events.json output

# 3. 独立全量重建验收
python3 verify.py \
  --nodes data/nodes.json \
  --requests data/requests.json \
  --events data/events.json \
  --output-dir output \
  --report output_verification.json

# 4. 查询接口
python3 query.py --output-dir output --event 5
python3 query.py --output-dir output --request-key 8/71/29
python3 query.py --output-dir output --event 3 --request-key 8/71/29

# 5. 测试
python3 -m unittest discover -s tests -v
```

`main.py` 是对 `tile_ring.py` 的兼容入口，二者参数相同。

## 输入格式

### 节点与环配置 `nodes.json`

```json
{
  "hash_algorithm": "sha256",
  "virtual_nodes_per_weight": 64,
  "nodes": [
    {
      "node_id": "edge-north-01",
      "region": "north",
      "weight": 4
    }
  ]
}
```

- `weight` 必须是正整数。
- 每个节点的虚拟节点数为 `weight * virtual_nodes_per_weight`。
- 虚拟节点键为 `"{node_id}#{sequence}"`，其中序号从 0 开始。
- 环配置也可通过 `--config config.json` 单独传入。

### 请求 `requests.json`

```json
{
  "requests": [
    {
      "request_key": "12/3371/1552",
      "z": 12,
      "x": 3371,
      "y": 1552,
      "region": "north",
      "bytes": 184320
    }
  ]
}
```

- 请求键规范形式为 `zoom/x/y`，摘要为 `sha256(request_key)`。
- `region` 用于亲和统计和负载分组。
- `bytes` 为可选字段；缺省时由请求键确定性派生估算值。

### 事件 `events.json`

```json
{
  "events": [
    {
      "event_seq": 1,
      "op": "weight_change",
      "node_id": "edge-east-01",
      "new_weight": 8
    },
    {
      "event_seq": 2,
      "op": "add_node",
      "node_id": "edge-south-02",
      "region": "south",
      "weight": 4
    },
    {
      "event_seq": 3,
      "op": "remove_node",
      "node_id": "edge-north-02"
    }
  ]
}
```

支持的事件操作为 `weight_change`、`add_node`、`remove_node`。`event_seq` 必须唯一且严格递增。事件 `0` 保留给初始环。

样例数据由 `generate_fixtures.py` 使用固定种子 `20261130` 生成，包含：

- 7 个初始边缘节点、5 个区域。
- 1800 条瓦片请求，覆盖缩放级别 8 到 14。
- 6 个事件，包含权重增减、新节点吸收相邻区间和旧节点完整下线。

## 环与定位规则

环上摘要按字典序升序排列。每个虚拟节点拥有区间：

```text
(previous_vnode_digest, current_vnode_digest]
```

请求摘要使用 `bisect_left` 找到第一个大于等于请求摘要的虚拟节点；若越过末尾则回绕到第一个虚拟节点。请求命中该虚拟节点所属节点。

`ring_*.json` 中每个虚拟节点包含：

- `digest`：虚拟节点摘要。
- `node_id`：所属节点。
- `sequence`：虚拟节点序号。
- `previous_vnode_digest` / `next_vnode_digest`：环上前后虚拟节点。
- `interval_start_exclusive` / `interval_end_inclusive`：拥有区间。
- `expected_digest`：自检时由虚拟节点键重新计算的摘要。

## 增量重映射

权重事件执行以下步骤：

1. 对比调整前后环的虚拟节点摘要集合，找出新增和删除的虚拟节点。
2. 将每个变动虚拟节点对应的拥有区间合并为摘要区间集合。
3. 仅对请求摘要落入移动区间的请求重新二分定位。
4. 其余请求沿用前一事件的后继虚拟节点和命中节点。
5. 另做一次完整全量重建，将所有归属、摘要、后继虚拟节点和映射原因字段逐请求比较。

`incremental/event_XXX_check.json` 记录：

- `covered_request_count`：增量重算请求数。
- `uncovered_reused_request_count`：沿用旧归属的请求数。
- `moved_intervals`：新环或旧环变动虚拟节点对应的具体区间。
- `effective_moved_ranges`：合并后的摘要区间。
- `full_rebuild_comparison.all_fields_equal`：逐字段全量比对结果。

若增量结果与全量重建不一致，程序以 `E_INCREMENTAL_MISMATCH` 终止后续汇总。

## 输出文件

主要文件位于 `--output-dir`：

| 文件 | 内容 |
| --- | --- |
| `manifest.json` | 运行状态、事件索引、输出文件 SHA-256 |
| `run_summary.json` | 运行摘要、事件数、请求数、增量覆盖统计 |
| `self_check.json` | 自检结果与具体错误记录 |
| `ring_initial.json` | 初始环快照 |
| `ring_event_XXX.json` | 每个事件后的环快照 |
| `assignments_initial.jsonl` | 初始逐请求归属 |
| `assignments_event_XXX.jsonl` | 每个事件后的逐请求归属 |
| `remaps.jsonl` | 所有节点变化请求 |
| `remap_summary.json` | 按事件的删除转投、新增吸收、非亲和映射统计 |
| `affinity_stats.json` | 按区域与缩放级别的亲和命中率变化 |
| `ledger.json` | 节点负载占比、字节估算和容量偏离账目 |
| `incremental/` | 权重事件的移动区间、增量重算子集和全量比对结果 |

逐请求归属记录包含请求键、请求摘要、后继虚拟节点摘要、命中节点、调整前后节点、是否变化、触发事件序号和映射原因。映射原因包括：

- `initial_placement`
- `source_node_deleted`
- `added_node_absorbs_interval`
- `weight_change_interval_shift`
- `weight_change_recalculated_same_node`
- `unchanged_outside_weight_moved_intervals`
- `unchanged_after_node_add`
- `unchanged_after_node_remove`
- `ring_shift_due_to_node_add`
- `ring_shift_due_to_node_remove`

## 亲和统计口径

`affinity_stats.json` 按 `region + zoom` 分组，所有比较使用同一组的固定请求总数作为分母。

每个事件同时给出两个口径：

- `cumulative_vs_initial`：调整前状态和调整后状态分别与初始归属比较。
- `local_adjustment`：仅比较事件前状态与事件后状态，直接反映本次调整造成的缓存亲和损失。

字段含义：

```text
affinity_hits = 调整后命中节点与比较基准相同的请求数
affinity_hit_rate = affinity_hits / total_requests
origin_requests = total_requests - affinity_hits
origin_amplification = origin_requests / total_requests
origin_request_delta = after_origin_requests - before_origin_requests
```

## 负载账目口径

`ledger.json` 为初始环和每个事件后的环分别计算：

- 各节点整体请求数和占比。
- 各区域与缩放级别下每个节点的请求数、请求占比和字节估算。
- 节点容量占比：`node.weight / 当前环所有节点权重之和`。
- 请求占比偏离：`request_share - capacity_share`。
- 字节占比偏离：`byte_share - capacity_share`。

每个状态输出请求占比偏离最大的节点及其 `region + zoom` 分组，同时给出字节占比偏离最大项。

## 自检与业务码

程序在生成汇总前检查所有环状态和请求：

- 节点虚拟节点数等于 `weight * virtual_nodes_per_weight`。
- 每个节点的虚拟节点序号集合为 `0..count-1`。
- 环摘要唯一且已排序。
- 虚拟节点摘要可由 `node_id#sequence` 复算。
- 每条请求的二分后继与线性扫描后继一致。

失败时只写 `self_check.json` 和失败态 `manifest.json`，不生成亲和、账目和重映射汇总。

- `E_WEIGHT_INVALID`：节点权重、配置、事件或加权虚拟节点数量不合法。
- `E_RING_MISMATCH`：摘要冲突、摘要复算失败或请求后继定位不一致。

## 查询接口

批量输出与查询共用同一份 JSONL/JSON 记录，查询不会重新生成不同格式的字段。

```bash
# 某个事件后的环状态；0 为初始环
python3 query.py --output-dir output --event 5

# 某条请求在初始环及所有事件下的命中轨迹
python3 query.py --output-dir output --request-key 8/71/29

# 同时查询
python3 query.py --output-dir output --event 3 --request-key 8/71/29
```

不存在的请求键返回结构化未命中响应，不抛出堆栈：

```json
{
  "status": "not_found",
  "business_code": "E_REQUEST_NOT_FOUND",
  "query_type": "request",
  "request": {
    "status": "not_found",
    "business_code": "E_REQUEST_NOT_FOUND",
    "request_key": "99/0/0",
    "matched_record_count": 0,
    "trajectory": []
  }
}
```

`query.py` 也提供可导入函数：

```python
from query import query_event, query_request, query_combined
```

## 独立验收

`verify.py` 不导入模拟器实现，而是自行解析输入、重建每个状态的环、全量计算每条请求，并核对：

- 环摘要、排序、唯一性和加权虚拟节点数量。
- 全部逐请求归属与依据字段。
- 增量覆盖集合、增量结果与全量重建结果。
- 删除节点请求是否全部转投。
- 亲和命中率及回源增量。
- 区域/缩放负载账目和容量偏离。
- `manifest.json` 中所有输出文件哈希与自检状态。

样例运行结果：

```text
requests=1800  ring_states=7  assignment_records=12600
weight_events=3  incremental_covered=201/65/115
remaps=747  region_zoom_groups=35  independent_verification=ok
```
