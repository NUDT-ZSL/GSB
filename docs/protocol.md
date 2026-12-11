# INK1 通知接入协议

本文定义 `inkernel` 读取的本地通知流格式、展开账目口径、预算位点和引用环判定。
所有字节区间均为 0 基、左闭右开的 `[byte_start, byte_end)`。

## 1. 帧布局

通知流由若干完整帧首尾拼接。每帧为：

| 偏移 | 宽度 | 字段 | 说明 |
|---:|---:|---|---|
| 0 | 4 | magic | ASCII `INK1` |
| 4 | 4 | total_size | 小端 `uint32`，含 16 字节头与 payload |
| 8 | 4 | payload_length | 小端 `uint32`，必须等于 `total_size - 16` |
| 12 | 4 | crc32 | payload 的 IEEE CRC-32，小端存储 |
| 16 | payload_length | payload | UTF-8 JSON 对象 |

单个 payload 必须是完整 JSON 对象，不允许尾随字段；缺少最后的 `}` 也属于畸形。
`total_size` 最大默认 256 KiB，可由 `--max-frame-bytes` 调整。

帧边界不依赖换行或分隔符。接收端可以按任意长度切块；只有完整的 `total_size`
字节并且 CRC 与结构检查通过后，帧才进入 JSON 展开。因此切点落在标记内部、
多字节 UTF-8 内部、JSON 转义内部或帧头/帧尾之间都不改变结果。

## 2. payload 字段

必需字段：

```json
{
  "msg": "M00000001",
  "print": "印张甲-000001",
  "order": "ORD-0001-晨",
  "declaredDepth": 4,
  "params": {
    "批次": "批次-00000-印张甲",
    "色组": {"青": "031%", "品": "082%"},
    "备注": "换行\n与制表\t"
  },
  "ref": null,
  "marker": "end"
}
```

- `msg`：通知消息标识。同一流内重复出现时，所有同标识记录都显式退回。
- `print` / `order`：印张标识与订单归属，原样进入账目。
- `declaredDepth`：发送端声明的参数对象最大层深。
- `params`：参数对象，必须是 JSON object。
- `ref`：引用字段，`null` 或另一条通知的 `msg`。本协议采用单出边引用图。
- `marker`：`end` 或 `cancel`。`cancel` 显式退回，不进入生产队列。

字符串支持 UTF-8、标准 JSON 转义和 `\uXXXX`（含合法代理对）。展开账目中的字符串
按解码后的 UTF-8 重新做最小 JSON 转义，因此输入使用 `\u5370` 还是直接写“印”都得到
同一展开值。

## 3. 层深、成员与展开值

- `params` 根对象层深为 1，直接成员对象为 2，依次递增。
- 数组本身不增加对象层深；数组中的对象按所在嵌套位置计层。
- `actual_depth` 是参数子树内实际出现的最大对象层深。
- `member_count` 是参数子树内所有对象的直接键值成员总数。
- `max_members_per_object` 是任一单个参数对象的直接成员数最大值。
- `expanded_value` 是参数子树的紧凑规范 JSON。对象键保持输入顺序，字符串解码后
  重新做最小转义，数字保留原 token，数组与空对象原样保留。
- `expanded_bytes` 是 `expanded_value` 的 UTF-8 字节数。

`declaredDepth != actual_depth` 时给出 `declared_depth_mismatch`，不得判为正常完成。

## 4. 三类预算

默认预算：

```text
max_depth                 = 12
max_members_per_object    = 24
max_expanded_bytes        = 4096
```

三类预算独立遍历并独立记录，任一类命中不会掩盖另外两类：

- `depth_budget`：首次进入层深大于 `max_depth` 的对象。`level` 为该对象层深，
  `byte_position` 为该对象 `{` 在流中的绝对字节偏移。
- `member_budget`：某对象第 `max_members_per_object + 1` 个直接成员出现时。
  `level` 为该对象层深，`byte_position` 为越界成员键起始引号的绝对偏移。
- `volume_budget`：规范展开值的 UTF-8 长度首次超过 `max_expanded_bytes` 时。
  `level` 为当前对象层深，`byte_position` 为使累计值跨界的成员值 token 起始偏移。

命中的完整列表写入 `budget_hits`；同时每个命中进入该通知的 `reasons`。预算命中后
仍完成结构解析以保留可定位诊断，但该通知裁决为 `return_for_resend`。

## 5. 引用环

每条通知最多有一个 `ref`。内核构造成函数式有向图，并以增量方式解析引用链：

- `on_cycle=true` 的记录位于真实环上。`cycle.path` 从本通知开始，沿真实引用边
  回到本通知，例如 `[C1, C2, C1]`。
- 展开后进入环但自身不在环上的记录 `reaches_cycle=true`、`on_cycle=false`；
  其路径从本通知开始并在实际环入口闭合。
- 引用不存在或指向畸形/截断记录时为 `unknown_reference`。
- 任一坏通知只影响自身和有明确引用依赖的通知；后续良构帧继续独立解析。

## 6. 截断、畸形与重同步

- 文件结束时仍有未完成帧，或帧声明长度大于剩余字节：产生 `truncated` 记录，
  区间为 `[帧起点, 可用末尾)`。
- 帧完整但 CRC 错：产生 `malformed_frame`，区间为 `[帧起点, 帧末尾)`。
- payload 结构/JSON 错、尾随字段、缺结束括号：产生 `malformed_json`。
- 截断帧后若出现下一份可验证帧，接收端在该帧 magic 处重同步；被截断范围不吞入
  下一份通知。
- 既有畸形记录只有在存在完整、可验证候选帧时才提前重同步；候选帧可能跨块，
  因此等待更多字节不会使详情随分块方式改变。

## 7. 显式裁决

每条通知都恰好产生一条账目和以下两档之一：

- `direct_ingest`：可进入今日生产队列。
- `return_for_resend`：需要退回重发。

显式保留并裁决的边界形态：

- 空参数对象：`shape=empty_params`，预算与声明层深都不命中时可入库。
- 单成员参数对象：`shape=single_member`，预算与声明层深都不命中时可入库。
- 重复消息标识：所有同标识记录 `duplicate_id=true`，全部退回；其他标识不受连带影响。
- `marker=cancel`：`cancelled`，退回。

`returns.jsonl` 每条退回记录至少含通知序号、消息与印张标识、原因类别、所停层级、
源字节区间、预算命中位点与环路径，可直接缩小到具体通知和具体层。

## 8. 分块时延与内存

每个 `feed(chunk)` 的时延从接收到该块开始，到该块触发的全部帧完成解析、预算和
可判定引用链更新为止。时延统计使用 1 微秒桶直方图，不保存逐块记录，因此逐字节
分块不会使内存随块数线性增长。

逐通知文本存放在分块文本池中，记录只保存稳定切片。默认文本池首块为 32 MiB、
后续块为 4 MiB，用于抑制反复小额分配和长尾抖动。
