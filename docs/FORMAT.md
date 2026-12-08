# PUPARC v1 归档格式与解码语义

本项目的题目没有提供既有二进制规范，因此交付物定义并实现了一套自洽的
`PUPARC v1` 格式。固定种子生成器 `tools/generate_corpus.py` 与 C++17 内核
`src/puppet_archive.cpp` 严格按本文档互操作；不依赖网络或第三方压缩库。

所有多字节整数均为小端序。变长整数使用 unsigned LEB128；业务有符号整数使用
zigzag + LEB128。CRC 均为 IEEE CRC-32（多项式 `0xEDB88320`，初始值与最终
异或均为 `0xFFFFFFFF`），与 Python `zlib.crc32` 一致。

## 1. 归档容器

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 8 | 魔数 `PUPARC01` |
| 8 | 2 | 格式版本，固定 `1` |
| 10 | 2 | 归档头长度，固定 `32` |
| 12 | 4 | 固定种子低 32 位 |
| 16 | 8 | 生成时间（Unix 毫秒） |
| 24 | 4 | 成员数量 |
| 28 | 4 | 标志位 |

归档头后顺序存放若干完整成员帧。文件末尾是 40 字节结束标记：

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 8 | `PUPEND01` |
| 8 | 2 | 版本 `1` |
| 10 | 2 | 标记长度 `40` |
| 12 | 4 | 实际成员数 |
| 16 | 4 | 标志 |
| 20 | 4 | 归档头与全部成员字节的 CRC32 |
| 24 | 8 | 结束标记前的前缀长度 |
| 32 | 4 | 结束标记前 32 字节的 CRC32 |
| 36 | 4 | 保留 |

缺少或截断结束标记时返回 `E_END_MARKER_MISSING`；魔数错误返回
`E_BAD_ARCHIVE_MAGIC`。成员帧自带长度，因此单个成员损坏不会破坏后续成员边界。

## 2. 成员帧

成员固定头为 64 字节：

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 8 | 成员魔数 `PUPMEM01` |
| 8 | 2 | 格式版本 `1` |
| 10 | 2 | 头长度 `64` |
| 12 | 4 | 全局成员序号；切分批次后仍保留 |
| 16 | 8 | 节目时刻，有符号 Unix 毫秒 |
| 24 | 4 | 记录工具版本（`1` 或 `2`） |
| 28 | 4 | 标志位（bit0 表示工具 v2） |
| 32 | 8 | 全部块帧总字节数 |
| 40 | 8 | 最终语义字段输出的声明解压尺寸 |
| 48 | 4 | 顶层块数量 |
| 52 | 4 | 成员 ID 的 UTF-8 字节长度 |
| 56 | 4 | 成员头前 56 字节 CRC32 |
| 60 | 4 | 保留零 |

固定头后是成员 ID 字节，再后是 `body_length` 字节的块序列。成员内所有定位
坐标默认相对于成员帧起点；`member_start_archive_offset` 与
`location.archive_offset` 是整文件绝对偏移，切分后可能变化，但成员相对坐标
保持稳定。

成员头魔数错误时，内核仍尝试读取偏移 12 的序号和偏移 52 的 ID 长度，使单成员
坏魔数在按批次切分后不会发生序号漂移。

## 3. 块帧

每个块以 48 字节头开始：

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 4 | 块魔数 `PBLK` |
| 4 | 2 | 版本 `1` |
| 6 | 2 | 头长度 `48` |
| 8 | 4 | 块序号 |
| 12 | 4 | 编码类型：`0=RAW`，`1=DICT`，`2=NESTED` |
| 16 | 4 | 块标志 |
| 20 | 4 | 保留 |
| 24 | 8 | 块负载长度 |
| 32 | 8 | 本层解码输出声明长度 |
| 40 | 4 | 块负载 CRC32 |
| 44 | 4 | 块头前 44 字节 CRC32 |

块总长度为 `48 + payload_length`。若声明负载超出当前成员剩余字节，返回
`E_LENGTH_MISMATCH` 并给出块头偏移 24 处的期望值与实际剩余值。CRC 不匹配
返回 `E_CHECKSUM_MISMATCH`，并区分 `block_header_crc` 与
`block_payload_crc` 阶段。

`RAW` 块的负载就是一个字段记录块，`declared_decoded_length` 必须等于负载长度。
`DICT` 块负载是下文的字典字节码。`NESTED` 块先用 DICT 字节码解出一个新的
块序列，再递归解码；递归深度默认上限 128。

## 4. 字典字节码

字节码由操作记录顺序组成。所有长度/偏移均为 LEB128 变长整数。

### 4.1 字面量

```text
OP_LITERAL = 0x10
uvarint literal_length
bytes     literal_length
```

输出时逐字节追加到当前层解码结果。

### 4.2 长度前缀字典引用

```text
OP_REF = 0x20
uvarint reference_length   # 本次复制的输出字节数（长度前缀）
uvarint dictionary_offset   # 成员字典竞技场中的绝对偏移
```

引用范围必须完整落在一个或多个已注册字典表项区间内。内核先解析相关增量更新，
再从共享字典竞技场复制 `[offset, offset+length)`。表项区间重叠本身不是错误；
只要依赖链收敛，就记录 `overlaps` 并以 `ok_overlap` 放行。

### 4.3 增量字典更新

```text
OP_UPDATE = 0x30
uvarint update_order       # 成员内更新序位，从 1 开始
uvarint entry_id           # 字典表项 ID
uvarint arena_offset       # 该表项在共享字典竞技场中的起始偏移
uvarint entry_length        # 解析后表项字节长度
uvarint recipe_length
bytes     recipe
```

Recipe 是小块序列：

```text
REC_RAW = 0x01
uvarint raw_length
bytes   raw

REC_ENTRY_REF = 0x02
uvarint target_entry_id
uvarint reference_offset
uvarint reference_length
```

`REC_ENTRY_REF` 构成字典更新依赖图。内核使用三色 DFS 与显式活动链检测环：

- 新表项：`new`
- 正在解析：`resolving`
- 已解析：`resolved`

再次进入 `resolving` 表项时立即抛出 `E_DICTIONARY_CYCLE`，并输出：

- 循环所在顶层块索引与成员相对块偏移；
- 循环起点更新序位和表项 ID；
- 完整引用链，每个节点含 `update_order`、`entry_id`、`block_index`、
  `block_offset`、`record_offset`、`ref_entry_id` 和闭合标记。

检测到循环后当前成员立即终止，不继续展开后续块。生成器中的循环用例均为
2–4 个节点，实际单成员解码耗时远低于 2 秒。

重叠安全成员会构造两个区间相交但 recipe 依赖为 DAG 的表项（例如
`[0,48)` 与 `[24,72)`，交集字节一致），内核输出 `ok_overlap` 和重叠坐标，
字段仍与真值完全一致。

## 5. 语义字段记录

非嵌套叶子块的解码输出是连续 TLV 字段记录：

```text
u16le tag
uvarint value_length
bytes value
```

当前业务字段：

| tag | 名称 | 编码 |
|---:|---|---|
| 1 | `cue_name` | UTF-8 字符串 |
| 2 | `string_lengths_mm` | `uvarint count` 后接 `count` 个 uvarint 提线长度 |
| 3 | `joints` | `uvarint joint_count`；每个关节含 UTF-8 名称长度前缀、zigzag 角度（0.1 度）、uvarint 张力百分比、zigzag 相位（0.1 度） |
| 4 | `calibration_wave` | 原始字节标定波形 |
| 5 | `cue_offsets_ms` | `uvarint count` 后接 `count` 个 zigzag 毫秒偏移 |

变长整数在边界截断时返回 `E_VARINT_TRUNCATED` 或
`E_VARINT_OVERFLOW`；TLV 声明值超过解码块返回 `E_FIELD_TRUNCATED`。

## 6. 预算与内存

成员头 `declared_uncompressed_size` 是最终叶子语义输出字节数。内核为整个成员
维护 `ExpansionBudget`：

```text
budget_limit = min(floor(declared_size * 105 / 100), hard_expansion_bytes)
```

每个解码层输出字节（包括 NESTED 中间层和叶子字段层）都计入预算；任何追加前
检查都会在越界时抛出 `E_EXPANSION_BUDGET`，并携带 `expected=limit` 与
`actual=已用+本次请求`。默认硬上限为 64 MiB/成员，另有限制单次成员帧
32 MiB，避免不可信长度导致大块预分配。

CLI 逐成员流式读取、逐成员输出 JSONL，不把整个归档载入内存。验收使用
`/usr/bin/time -v` 测量进程最大常驻内存；当前 239 MB 混合批次和 25 MB、
24 个 32 层嵌套成员批次的峰值 RSS 均约 13 MiB，远低于 256 MiB。

## 7. 错误码与可定位片段

| 错误码 | 触发变异/条件 |
|---|---|
| `E_BAD_ARCHIVE_MAGIC` | 归档首魔数错误 |
| `E_BAD_MEMBER_MAGIC` | 成员魔数错误 |
| `E_BAD_BLOCK_MAGIC` | 块魔数错误 |
| `E_END_MARKER_MISSING` | 结束标记缺失或截断 |
| `E_END_MARKER_INVALID` | 结束标记存在但计数/内容非法 |
| `E_VARINT_TRUNCATED` | 块码或字段中的 LEB128 被截断 |
| `E_VARINT_OVERFLOW` | LEB128 超出 uint64 |
| `E_FIELD_TRUNCATED` | 字段 TLV/结构截断 |
| `E_LENGTH_MISMATCH` | 块/成员/字段声明长度与实际不符 |
| `E_CHECKSUM_MISMATCH` | 成员头、块头或块负载 CRC 失败 |
| `E_UNKNOWN_OPCODE` | 未知块操作或 recipe 标签 |
| `E_UNKNOWN_ENCODING` | 未知块编码 |
| `E_DICTIONARY_REFERENCE` | 字典偏移/长度越界或目标表项缺失 |
| `E_DICTIONARY_CYCLE` | 字典更新依赖图循环 |
| `E_EXPANSION_BUDGET` | 展开总量超过 1.05 倍预算 |
| `E_NESTING_DEPTH` | 嵌套深度超过配置 |
| `E_TRUNCATED_FRAME` | 帧头/负载意外 EOF |
| `E_UNSUPPORTED_VERSION` | 不支持的版本或头长度 |
| `E_IO_ERROR` | 文件读写或内部异常 |

每个成员拒绝记录都包含 `location`、`repro_start` 和 `repro_hex`。复现片段从
错误位置前 16 字节开始，默认最多 112 字节；循环和块错误从对应块头/操作位置
选取最小上下文。CLI 可用 `--rejections` 单独回读所有拒绝记录。

## 8. 切分一致性

`puppet_cli split` 按成员范围复制原始成员帧，重新生成批次归档头成员数和结束
标记；成员头中的全局序号、成员相对偏移和错误片段不变。验收脚本对整批解码与
`--batch-size 1/3/7` 多批解码结果做规范化 JSON 比较，忽略批次文件绝对偏移和
耗时字段，其余字段必须逐字段一致。

## 9. 固定种子语料

默认种子 `20261209`。`python3 tools/generate_corpus.py all --out-dir corpus`
生成：

- `cases.paf` / `cases_truth.jsonl`：14 个全类别小成员；
- `mutations/` 与 `mutation_truth.json`：7 类区分变异；
- `mixed_200mb.paf` / `mixed_truth.jsonl`：1000 成员、239,481,106 字节，
  其中 150 个循环/预算/结构畸形成员，比例正好 15%；
- `normal_200mb.paf` / `normal_truth.jsonl`：1000 个全正常对照，
  253,911,019 字节；
- `corpus_manifest.json`：规模、计数和种子清单。

另外可由验收流程使用的 `deep_batch.paf` 包含 24 个深度 32、每成员约 1 MiB
字典种子的深层嵌套成员。
