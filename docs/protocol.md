# TVR1 热真空步骤记录流协议

题面没有给出既有字节布局，本工程定义自包含的 `TVR1` 记录协议、流式接收口径和
JSON 交换结果。C++ 内核、确定性语料生成器、独立 Python oracle 与验收器均以本文
档为准。

## 1. 定长记录头

每条记录从 `TVR1` 开始，头固定 64 字节，小端序、无对齐填充。记录头 CRC 覆盖
`[0,48)`。

| 偏移 | 长度 | 字段 | 类型 | 含义 |
|---:|---:|---|---|---|
| 0 | 4 | `magic` | bytes | ASCII `TVR1` |
| 4 | 2 | `version` | u16 | 固定 1 |
| 6 | 2 | `header_size` | u16 | 固定 64 |
| 8 | 4 | `record_length` | u32 | 整条记录的声明长度 |
| 12 | 4 | `flags` | u32 | 保留，当前为 0 |
| 16 | 2 | `device_length` | u16 | UTF-8 设备名字节数 |
| 18 | 2 | `extension_count` | u16 | 扩展 TLV 字段数 |
| 20 | 4 | `step_no` | u32 | 步骤序号 |
| 24 | 4 | `payload_crc32` | u32 | 设备名+核心参数+扩展块 CRC-32 |
| 28 | 4 | `extension_length` | u32 | 扩展块总字节数 |
| 32 | 4 | `presence_mask` | u32 | 四个核心参数的缺测掩码 |
| 36 | 4 | `reserved` | u32 | 固定 0 |
| 40 | 8 | `record_sequence` | u64 | 设备侧记录序号，原样保留 |
| 48 | 4 | `header_crc32` | u32 | 覆盖头字节 `[0,48)` |
| 52 | 12 | `reserved_tail` | bytes | 固定 0 |

结构长度必须满足：

```text
record_length = 64 + device_length + 16 + extension_length + 8
```

不满足该等式、声明长度超上限、尾标记或整条记录 CRC 不符时，整条记录归入
`header_length_conflict`，不会采信其中任何参数字段。

## 2. 记录体

记录体顺序固定：

1. `device_id`：`device_length` 个 UTF-8 字节，可含中文等多字节字符；
2. 核心参数块：16 字节；
3. 扩展参数块：`extension_length` 字节；
4. 8 字节尾标记：ASCII `TVE1` + 整条记录（不含尾标记）的 CRC-32。

核心参数块：

| 块内偏移 | 长度 | 字段 | 编码 |
|---:|---:|---|---|
| 0 | 4 | `load_rate_milli` | 加载率 ×1000，i32 |
| 4 | 4 | `vacuum_milli_pa` | 真空度（mPa），i32 |
| 8 | 4 | `temperature_centi_c` | 温度（℃）×100，i32 |
| 12 | 4 | `hold_duration_seconds` | 保持时长秒，u32 |

`presence_mask` 位：

| bit | 字段 |
|---:|---|
| 0 | `load_rate` |
| 1 | `vacuum` |
| 2 | `temperature` |
| 3 | `hold_duration` |

缺测字段对应核心值由发送端写零，采信结论仍保留该记录，同时 `missing_mask =
presence_mask ^ 0xF`，并按字段生成重发清单。

## 3. 扩展参数 TLV

每个扩展字段 8 字节头 + 变长值：

```text
u8 field_id | u8 type | u16 reserved | u32 length | value[length]
```

类型：

| type | 含义 |
|---:|---|
| 1 | u32 |
| 2 | i32 |
| 3 | UTF-8 text |
| 4 | u64 |

扩展块的 TLV 必须恰好覆盖 `extension_length`，字段数必须等于
`extension_count`。以下情形归入 `extension_block_error`：

- `extension_count > 0` 但 `extension_length == 0`：扩展块缺失；
- 某个 TLV 头或值越过声明扩展长度；
- 字段长度与类型不符、字段数不足或多余；
- `extension_count == 0` 但出现扩展字节。

扩展块错误只拒绝当前记录；解析器继续从本条记录声明长度之后接收下一条记录。

## 4. 填充与空行

记录之间允许任意非 `TVR1` 字节，包括 NUL、空白、CR/LF 空行与 0x7F 等。扫描时
这些字节计入 `filler_bytes`，但不产生记录。只含填充与空行的批次会输出
`padding_only=true`、`record_candidates=0`，不会静默当作普通空批次。

## 5. 拒绝类别

互不包含的三个类别：

1. `header_length_conflict`：头声明的记录长度与结构长度冲突，或尾标记/记录 CRC
   指示声明边界不是真实边界；
2. `extension_block_error`：声明长度本身一致，但扩展参数块缺失、越界、字段数
   或类型不符；
3. `tail_truncated`：批次在文件 EOF 处仍有未完整到达的记录或记录头。

EOF 优先把尚未收全的候选记录判为 `tail_truncated`，绝不凑足声明长度后采信。
`header_length_conflict` 后，解析器从该记录起点后一个字节重新搜索带有效
`magic/version/header_size/header_crc32` 的下一记录头，因此不会把后续合法记录
并入拒绝记录。`extension_block_error` 的声明边界仍可信，直接跳到记录末尾继续。

`record_index` 为批内从 0 开始的候选记录序号；`start_offset` 为记录头
`TVR1` 在批次文件中的绝对字节偏移。拒绝记录的类别、详情、序号与偏移均写入
`*.rejected.jsonl`。

## 6. 重发清单

`*.retransmit.jsonl` 对每个异常记录最多产生一条：

- 缺测参数：`scope=missing_parameters`，仅列真正缺测的字段；
- 整条拒绝：`scope=rejected_record`，列出四个待重发参数，并在
  `conflicting_fields` 中给出 `record_header` 或 `extension_block`。

每条都带 `device_id`、`step_no`、`record_index`、`start_offset`、
`missing_fields`、`conflicting_fields` 与首末字段范围。条目数不超过候选记录数。

## 7. 结果文件

`tvstep process` 输出：

| 文件 | 内容 |
|---|---|
| `PREFIX.accepted.jsonl` | 每条采信记录的六个业务字段、缺测掩码与完整扩展字段 |
| `PREFIX.rejected.jsonl` | 拒绝类别、详情、记录序号、段内起始偏移 |
| `PREFIX.retransmit.jsonl` | 设备/步骤/字段范围/起始偏移的重发清单 |
| `PREFIX.summary.json` | 采信数、三类拒绝段数、批次字节、耗时、峰值 RSS 与块时延 |

采信记录的标量值同时给出定点整数和十进制文本，避免浮点格式化差异；扩展字段按
TLV 原长度和完整值输出，三倍规模不截短。

## 8. 流式与并行口径

单线程 `StreamParser` 只保留当前未完成记录与少量扫描窗口；每批内存不随历史记录
增长。超过 512 MiB 的固定/突发大块批次自动启用最多 4 个工作线程：

1. 生产者按 64 KiB 块推进，只在完整记录边界复制当前记录；
2. 工作线程校验 CRC、解析扩展字段并生成记录 JSON；
3. 单写入线程按 `record_index` 顺序落盘，队列有界；
4. 若工作线程发现声明边界本身不可信，CLI 自动丢弃该轮并回退到顺序重同步路径，
   以保证拒绝后的合法记录不被吞并。

因此并行只改变耗时，不改变逐记录结论、拒绝类别、偏移或重发清单。

## 9. 确定性摘要

为使并行与顺序结果一致，每条记录先按固定字段顺序拼成规范字节串（记录序号、
起始偏移、长度、设备名、核心参数、缺测掩码与完整扩展值），再用两个不同初值的
CRC-32 组成 64 位逐记录贡献并做 64 位终混。批次摘要按逐记录贡献异或聚合，
最后再做一次终混。异或聚合与记录处理先后无关；独立 oracle 使用 Python 标准库
的 C 加速 CRC 实现同一规范字节串。

`elapsed_ns`、`peak_rss_kib` 与 `feed_latency` 是运行观测值；其余摘要字段与
到达切分方式无关。
