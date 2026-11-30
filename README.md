# 铁路调度网关 QPACK 可复核内核

本项目实现题面要求的本地调度网关内核。它从按逻辑时刻到达的 QPACK
头部块事件出发，维护编码端/解码端两份动态表，处理多流乱序引用、阻塞
等待、优先级裁决、容量驱逐和运行期参数重算，并输出可逐项核对的解码
结果、表快照、逐流归因和诊断指标。

实现只使用 Python 3 标准库，不依赖网络、账号或第三方包。内置 RFC 9204
QPACK 静态表、RFC 7541 Huffman 表、前缀整数/字符串、编码器指令和字段
行解码。

## 快速开始

```bash
# 本地重放，一份 JSON 输入得到完整报告
python3 run_gateway.py vectors/qpack_standard.json -o /tmp/report.json

# 启动 UDP 回显服务（端口 0 自动分配，并写 port 文件）
python3 udp_echo_server.py --port 0 --port-file /tmp/gateway.port

# 从 UDP 服务提交工程并取回完整报告
python3 gateway_client.py vectors/out_of_order_eviction_cancel.json \
  --port "$(python3 -c 'import json; print(json.load(open("/tmp/gateway.port"))["port"])')" \
  -o /tmp/udp-report.json

# 验收测试
python3 -m unittest -v tests.test_gateway
```

`gateway_server.py` 与 `udp_echo_server.py` 等价，`gateway_client.py` 是
UDP 客户端，`run_gateway.py` 是本地 CLI。

## 输入格式

工作负载顶层包含 `config` 和 `events`。事件严格按
`(logical_time, 输入顺序)` 处理；逻辑时刻相同的事件保持数组顺序。

```json
{
  "config": {
    "dynamic_table_capacity": 256,
    "max_blocked_streams": 2,
    "encoder_insert_count": 0,
    "decoder_insert_count": 0,
    "strict_stream_ids": false,
    "priority_mode": "higher_is_better",
    "initial_entries": [
      {"absolute_index": 0, "name": "x", "value": "1"}
    ]
  },
  "events": [
    {
      "event_id": 1,
      "logical_time": 0,
      "type": "insert",
      "name": "x",
      "value": "1"
    },
    {
      "event_id": 2,
      "logical_time": 1,
      "type": "header_block",
      "stream_id": 4,
      "priority": 10,
      "field_section": {
        "required_insert_count": 1,
        "base": 1,
        "field_lines": [
          {"kind": "indexed", "table": "dynamic", "index": 0}
        ]
      }
    }
  ]
}
```

### 配置

- `dynamic_table_capacity`：动态表容量，字节。
- `max_blocked_streams`：允许同时等待的流数。
- `encoder_insert_count` / `decoder_insert_count`：初始插入计数。
- `initial_encoder_entries` / `initial_decoder_entries`：可选初始保留条目。
- `initial_entries`：两端共用的初始保留条目。
- `strict_stream_ids`：为 `true` 时同一工程内禁止任何流号复用；默认允许
  不同逻辑时刻在同一流上继续发送头部块。
- `priority_mode`：`higher_is_better`（默认，数值越大越优先）或
  `lower_is_better`/`urgency`（数值越小越优先）。

插入计数使用 QPACK 的总插入数语义：第一个插入的绝对索引为 `0`，完成后
`insert_count == 1`。显式 `insertion_count` 表示本次插入完成后的总计数，
因此下一个插入必须等于当前计数加一；否则返回 `E_COUNT_GAP`。

### 事件类型

- `insert`：插入新条目，字段为 `name`、`value`，可选
  `insertion_count`、`apply_to`（`both`/`encoder`/`decoder`）。
- `duplicate`：按 `absolute_index` / `duplicate_of`（绝对索引）或
  `relative_index` / `index`（编码器当前相对索引）复制现有条目。
- `reference`：仅对既有动态条目的引用计数加一，不插入、不改变表序。
- `encoder_instructions`：`encoder_hex` 或 `encoder_instructions` 中的
  原始编码器流字节，支持 Set Capacity、Insert with Name Reference、
  Insert with Literal Name 和 Duplicate。
- `header_block`：原始字节放在 `encoded`/`hex`，或使用 `field_section`
  语义描述。也可以只给 `headers`，此时按全字面量块处理。
- `config`：运行期修改 `capacity` 和/或 `max_blocked_streams`。
- `decoder_advance`：显式推进解码端插入计数，用于模拟编码器流延迟投递。

原始 QPACK 头部块示例：

```json
{
  "event_id": 7,
  "logical_time": 6,
  "type": "header_block",
  "stream_id": 8,
  "encoded": "050080c181"
}
```

语义字段行支持 `indexed`、`literal_name_ref`、`literal`，动态索引可给
`index`（相对 `base`）、`post_base: true` 或直接 `absolute_index`。这使
人工构造的“引用被驱逐条目”案例不必绕过 QPACK 的 RIC 回绕限制。

## 状态与裁决语义

### 双动态表

每个插入了的绝对索引在编码端和解码端各自对应一个条目。新条目进入队首，
相对索引 `0` 是最新条目；容量不足时从队尾驱逐。条目大小按 QPACK 定义为
`len(name) + len(value) + 32` 字节。入队顺序、容量和插入计数完全确定。

每处理一个块都会输出：

- 该块到达（或最终恢复）时的编码端/解码端快照；
- `relative_index_to_entry` 与 `absolute_index_to_entry`；
- 当前占用字节、容量、插入计数；
- `consistency.per_insert_count`，逐插入计数比较两份表，并要求共同范围内
  的名称、值和大小一致。

头部块引用动态条目时，两端对应条目的 `reference_count` 都加一；仅更新
引用计数，不改变表序。QPACK 的 Duplicate 编码器指令则是插入一条新条目。

### 阻塞、恢复与优先级

若 `max(required_insert_count, max(dynamic_ref)+1)` 大于解码端已见插入
计数，块进入等待，并记录最小所需插入计数和缺口。插入计数补齐后，所有
已就绪等待块按等待入队顺序恢复。恢复时重新从最终表状态解析实际请求头，
结果与未阻塞直接解码一致；报告包含恢复序号、等待逻辑时刻和计数增量。

阻塞流数达到上限时：

1. 优先级数值高者保留；
2. 最低优先级者成为取消候选；
3. 同优先级时，先到达者被取消（保留新到达者）。

取消记录包含流号、事件号、取消时已等待的逻辑时刻、候选集和裁决依据。
取消流后续头部块标记为终止流错误，不进入等待队列。

### 三种阻塞归因

- `missing_insert_count`：所需插入计数尚未到达；后续补齐后可恢复。
- `capacity_evicted`：引用索引已被容量驱逐；记录被驱逐条目、驱逐时容量
  和越界字节数，不能通过继续等待恢复。
- `blocking_limit_cancelled`：被阻塞流上限的优先级/同优先级策略取消。

`streams[]` 按流号排序，每个流内按事件到达顺序列出块和归因，每条归因都可
通过 `event_id` 映射回具体头部块。

### 参数变更与重算

`config` 事件从当前逻辑时刻生效：

- 容量缩小时两端表同步驱逐尾部条目；仍等待且引用被驱逐的块立即按容量
  归因结束。
- 阻塞上限缩小时按同样的最低优先级/同优先级早些到达策略取消多余等待流。
- 已成功解码的流输出保持不变，其流号记录在
  `replans[].preserved_successful_streams`。
- `replans[]` 记录重算前后的参数、被重新检查的等待事件、被取消事件和
  后续事件。

报告中的 `replay_verification` 会从初始快照重放完整事件时间线，逐块比较
两份表在插入计数上的状态，并比较最终表状态。`replans[].replay_check`
指向该复核结果。

## 输出结构

顶层主要字段：

- `blocks[]`：逐块解码结果、流号、状态、请求头、字段行、等待/恢复信息和
  表快照。
- `streams[]`：按流号排序的明细、归因序列、等待总数/最大值和错误码。
- `metrics`：动态表命中率、字段统计、逐流等待、驱逐计数/字节、状态计数
  和核对布尔值。
- `snapshot`：最终双表状态与逐计数一致性结果。
- `replans[]`：参数变化和重算范围。
- `pending_waits[]`：报告终点仍未恢复的等待。
- `flow_errors[]`：流级取消/容量失效错误记录。
- `replay_verification`：全时间线独立重放核对。

动态表命中率定义：

```text
dynamic_table_hit_rate =
  (动态值命中 + 动态名称命中) / 已成功解码字段行总数
```

同时输出 `dynamic_table_full_value_hit_rate`，它只统计取回完整名称和值的
动态索引命中。`metrics.reconciliation` 会核对等待总和、等待次数、归因计数、
驱逐计数/字节和逐块字段统计是否与明细逐项相等。

## 校验错误

一次 `submit` 在克隆状态上原子执行。任何校验失败都丢弃整批，已有状态不变：

- `E_BAD_BLOCK`：缺少事件编号、事件结构非法、十六进制非法、重复事件号等。
- `E_COUNT_GAP`：插入计数跳跃、回退、初始计数互相矛盾或解码端推进越界。
- `E_DUP_STREAM`：默认拒绝同一逻辑时刻的重复流号；开启
  `strict_stream_ids` 后拒绝任意流号复用。

QPACK 容量引用失效属于业务归因结果，不会回滚整个工程；对应块以
`status: "failed"` 和 `E_QPACK_CAPACITY_EVICTED` 记录。

## UDP 服务

服务使用标准库 `socket`。小响应直接回显 JSON；超过 1000 字节的请求或响应
自动使用带 `transfer_id/index/count` 的 base64 分片协议，并在客户端重组。
这避免依赖本机回环的大 UDP 数据报行为，同时保持“按事件提交、回传完整报告”
的接口。

常用请求：

```json
{"op": "ping"}
{"op": "run", "session_id": "demo", "workload": {...}}
{"op": "snapshot", "session_id": "demo"}
{"op": "submit", "session_id": "demo", "events": [...]}
{"op": "reconfigure", "session_id": "demo", "capacity": 512,
 "max_blocked_streams": 3}
```

## 仓库内容

- `gateway/qpack.py`：QPACK 线格式解析。
- `gateway/dynamic_table.py`：双表条目、容量驱逐和快照。
- `gateway/engine.py`：事件状态机、阻塞/恢复/优先级、归因、指标和重算。
- `gateway/udp_service.py`：UDP 分片服务。
- `vectors/qpack_standard.json`：RFC 9204 Appendix B 标准头部块案例。
- `vectors/out_of_order_eviction_cancel.json`：乱序、恢复、驱逐和上限取消。
- `vectors/config_replan.json`：容量/上限变更及重算。
- `vectors/invalid_inputs.json`：三个业务错误码案例。
- `tests/test_gateway.py`：标准库 `unittest` 验收测试。
