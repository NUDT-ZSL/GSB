# SegmentLedger 协议与账目口径（SLR1）

本工程在题面未提供既有二进制规范的情况下定义自包含协议。验收器、生成器和
C++ 实现均以本文档为准；`tools/verify_acceptance.py` 是不共享归约代码的独立
oracle，直接按字节解析并重新求和。

## 1. SLR1 定长记录

每条记录固定 28 字节，小端序，无填充、无帧头长度字段。文件长度必须是 28 的
整数倍；批次位置由文件内从零开始的记录序号和字节偏移共同确定。

| 偏移 | 长度 | 字段 | 类型 | 含义 |
|---:|---:|---|---|---|
| 0 | 4 | `magic` | `uint32 LE` | 固定 `0x31524C53`，字节序列为 `53 4C 52 31`，即 ASCII `SLR1` |
| 4 | 4 | `ply_id` | `uint32 LE` | 铺层编号 |
| 8 | 2 | `channel` | `uint16 LE` | 超声通道 |
| 10 | 2 | `step_no` | `uint16 LE` | 加载步序号 |
| 12 | 8 | `load_milli` | `int64 LE` | 载荷采样值 × `1000` 的有符号定点整数 |
| 20 | 4 | `segment_code` | `uint32 LE` | 分段归属码 |
| 24 | 4 | `reserved` | `uint32 LE` | 保留字段，生成器写 0 |

例如载荷 `12.345` 编码为 `12345`；`-0.250` 编码为 `-250`。累计使用整数
加法和 `__int128` 中间值，因此记录到达顺序、批次切分和声明顺序不会改变求和
结果。JSON 输出同时提供 `total_milli`（精确十进制整数字符串）和
`total_value`（三位小数文本）。

## 2. 分段口径声明

声明文件为 UTF-8 JSON，示例：

```json
{
  "schema": "segment-ledger-declaration/v1",
  "batch_set_id": "CSB-EDGE",
  "record_format": "SLR1",
  "record_size": 28,
  "byte_order": "little-endian",
  "load_scale": 1000,
  "sort_rule": "declaration",
  "segments": [
    {"code": 9001, "name": "EMPTY-EDGE-A", "kind": "declared_empty"},
    {"code": 9004, "name": "CROSS-EDGE", "kind": "cross_batch_disconnect"}
  ]
}
```

规则：

- `segments[].code` 是本批次集合的唯一账目键；重复声明码直接报错。
- 声明集合包含空分段和单记录分段；即使没有任何记录，结果也必须包含该码。
- `sort_rule="declaration"` 时报告数组按声明数组顺序输出；
  `sort_rule="code_asc"` 时按数值码升序输出。
- 改变声明数组顺序只改变展示顺序；按 `code` 归一化后的累计量、计数、归属和
  差异清单必须逐字段一致。
- 记录中的 `segment_code` 必须存在于声明集合；未声明码触发
  `UNDECLARED_SEGMENT_CODE`，不会隐式创建第二个分段。

## 3. 批次清单

`aggregate` 和验收器使用 manifest 描述一个封口批次集合：

```json
{
  "schema": "segment-ledger-manifest/v1",
  "batch_set_id": "CSB-EDGE",
  "declaration": "../declaration.json",
  "batches": [
    {"id": "EDGE-B0", "path": "batches/batch_000000.bin", "records": 4},
    {"id": "EDGE-B1", "path": "batches/batch_000001.bin", "records": 2}
  ]
}
```

相对路径相对于 manifest 文件所在目录解析。manifest 的顺序就是连续调用顺序；
同一 `segment_code` 在多个 batch 中出现时进入同一个槽位。批次切分位置改变
只改变记录被分组的方式，不改变全部记录的集合和全局账目。

## 4. 结果账目

`aggregate --out result.json` 的核心结构：

```json
{
  "schema": "segment-ledger-result/v1",
  "batch_set_id": "CSB-EDGE",
  "sort_rule": "declaration",
  "totals": {"record_count": 9, "global_count": 9,
             "global_total_milli": "12600", "global_total_value": "12.600"},
  "segments": [
    {
      "code": 9004,
      "name": "CROSS-EDGE",
      "total_milli": "4000",
      "total_value": "4.000",
      "count": 2,
      "coverage": "observed",
      "batch_count": 2,
      "first_location": {"batch_id": "EDGE-B0", "record_index": 0, "byte_offset": 0},
      "last_location": {"batch_id": "EDGE-B2", "record_index": 0, "byte_offset": 0}
    }
  ],
  "attribution": {"declared_segment_count": 5, "empty_segment_count": 2,
                  "unique_segment_codes": 5, "duplicate_segment_codes": 0,
                  "missing_declared_codes": [9001, 9002], "undeclared_codes": []},
  "differences": [],
  "difference_count": 0
}
```

`coverage` 取值：

- `declared_empty`：计数为 0；
- `single_record`：计数恰好为 1；
- `observed`：计数大于 1。

位置对象中的 `byte_offset` 是批次文件内偏移；配合 `path`、`record_index`
和 `batch_id` 可直接回到原始定长记录。

## 5. 有状态高频调用

`process` 每次调用加载文本状态文件、处理一个批次、原子替换状态并输出当前
累计账目。状态按声明分段数有界，不保存记录明细。`--batch-sequence` 传入
单调批次序号，用于正确统计每个分段出现在多少个批次中。最后一批后执行
`seal` 可导出最终结果；在封口前，每次 `process` 都返回当时已可确定的累计值，
不会等待未来批次。

状态格式是 `segment-ledger-state/v1` JSON，包含每个码的精确累计、计数、
批次计数和首末位置；状态与声明的 `batch_set_id` 不一致时拒绝合并。

## 6. 差异对账

`reconcile` 先从全部 manifest 记录计算权威账目，再读取候选报告
（`segment-ledger-result/v1` 的 `segments[]`，或简化 `entries[]`），输出：

- `segment_code` / `segment_name`；
- `direction`：`candidate_over_expected`、`candidate_under_expected`、
  `coverage_count_mismatch`、`missing_candidate_segment`、
  `unexpected_candidate_segment`；
- `expected_total_milli`、`candidate_total_milli`、
  `difference_milli`（候选 − 权威）和 `difference_value`；
- 期望/候选计数与 `count_difference`；
- 可回查的 `location`。

存在差异时 CLI 退出码为 3；用法或输入错误为 2；完全一致为 0。

## 7. 批次资源摘要

`aggregate --batch-summary batches.jsonl` 每个批次输出一行：

```json
{"batch_id":"B000000","path":"/.../batch_000000.bin","batch_sequence":0,
 "records":256,"bytes":7168,"elapsed_ns":18142,"rss_kib":4432}
```

`--summary-out summary.json` 额外给出批次数、总记录/字节、总耗时、
records/s、MiB/s、调用延迟 mean/p50/p95/max 和进程 `VmHWM`。摘要粒度固定
为批次，不随记录数追加逐条明细。

## 8. 性能与内存测量口径

验收器的 r3 门限使用：

- 小档：`scale_4k/whole.bin`，4,096 条；
- 大档：`scale_300k/whole.bin`，307,200 条；
- 每档先预热 5 次，再交错测量 41 次全新 CLI 进程；
- 父验收进程固定到一个 CPU 亲和核，子进程继承；
- 墙钟包含进程启动、JSON 声明/manifest 解析、流式读取归约、结果 JSON
  序列化和原子输出；
- p95/max 使用最近秩统计；吞吐 = 记录数 / 平均单次墙钟。

门限按题面执行：大/小吞吐比 ≥ 15；大/小 p95 与 max 比值均 ≤ 5。内存门限
使用一次 fresh `aggregate --summary-out` 中 CLI 自报的 `VmHWM`：300k 档
≤ 96 MiB，且相对 4k 档增幅 ≤ 4×。重复吞吐波动使用 5 个独立 bench 进程、
每进程 31 个计时轮（另加 5 轮预热）的合计吞吐计算跨运行 CV，要求 ≤ 10%。
