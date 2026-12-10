# wxarchive 归档协议与回读口径

本文档是 C++ 内核、CLI、Python oracle 与验收脚本共同遵守的格式说明。题面没有
规定既有字节布局，因此本工程定义并实现 `WXF1` 不可变帧、`WIX1` 逐通报索引和
`wx-arrival/v1` JSONL 交换记录。

## 1. 输入记录 `wx-arrival/v1`

`wxarchive ingest` 读取 JSONL，每行一条到达记录。必需字段是 `body`，其余字段
用于边界、修订和单位核对。CLI 同时接受少量别名，方便网关直接导出。

| 字段 | 必需 | 说明 |
|---|---|---|
| `arrival_id` | 否 | 到达批次内标识；缺省由行号生成 |
| `message_type` | 否 | `METAR` 或 `SPECI`；缺省从正文首词读取 |
| `message_id` | 否 | 同一气象通报跨修订共享的标识 |
| `station` | 否 | 若给出则必须与正文站号一致 |
| `revision` | 否 | 修订标识；缺失时明确按“无修订”归属 |
| `body` | 是 | 原始 METAR/SPECI 报文字节 |
| `source_start` / `source_end` | 否 | 原交换流中的半开区间 `[start,end)` |
| `complete` | 否 | 默认 `true`；`false` 表示消息边界处截断 |
| `truncated` | 否 | 等价于 `complete=false` |
| `units.wind_speed` | 否 | `KT` 或 `MPS`，用于核对正文 |
| `units.visibility` | 否 | `m`、`SM` 或 `KM`，用于核对正文 |
| `units.qnh` | 否 | `hPa` 或 `inHg`，用于核对正文 |
| `category`, `schema` | 否 | 语料与验收元数据，不参与编码 |

示例：

```json
{"arrival_id":"s2","message_type":"METAR","message_id":"EDGE-REV","revision":"1","body":"METAR ZBAA 111200Z 18008KT 9999 Q1011=","complete":true,"source_start":30,"source_end":68}
```

别名：

- 正文：`body`、`message`、`text`、`raw`
- 类型：`message_type`、`report_type`、`type`
- 修订：`revision`、`revision_id`、`rev`
- 通报标识：`message_id`、`report_id`
- 边界：`source_start`/`source_end`、`start`/`end`、`boundary.start`/`end`

## 2. 数值字段与编码

字段只从正文重新解析，预计算字段或网关缓存不参与写帧。这样塔台回读始终与正文
同源，不会把旧能见度或修正海压复制进新修订。

| 字段 | 识别规则 | 归档值 | 取值范围 |
|---|---|---|---|
| 时间 | `ddhhmmZ` | `ddhhmm` 十进制整数 | day 01..31，hour 00..23，minute 00..59 |
| 风向 | `ddd` 或 `VRB` | 度 | 000..360；`VRB` 不置方向存在位 |
| 风速/阵风 | 2 或 3 位数字 + `KT`/`MPS` | 单位值的 10 倍 | KT ≤250/300，MPS ≤75/100 |
| 能见度 | 4 位公制、`CAVOK`、`SM` 分数/小数、`KM` 小数 | 公制米；SM×100；KM×10 | 公制 0000..9999，SM ≤10.00，KM ≤100.0 |
| 修正海压 | `Qhhhh`、`Qhhhh.h`、`Ahhhh` | hPa×10 或 inHg×100 | hPa 800.0..1100.0，inHg 20.00..35.00 |

`CAVOK` 是结构化缺省，能见度存在位为 0。缺失字段同样只清存在位，不写默认值。
非标准写法、越界值、重复字段或与 `units` 声明冲突时，整条通报拒绝编码，不写入
残缺帧；同批其余通报继续处理。

## 3. 帧格式 `WXF1`

每帧固定 64 字节头 + 原始报文字节。所有整数为小端序，无对齐填充。

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 4 | magic `WXF1` (`0x31465857`) |
| 4 | 2 | version = 1 |
| 6 | 2 | header_size = 64 |
| 8 | 8 | arrival_sequence |
| 16 | 4 | payload_length |
| 20 | 2 | message_type：1=METAR，2=SPECI |
| 22 | 2 | reserved = 0 |
| 24 | 4 | flags |
| 28 | 4 | field_presence |
| 32 | 4 | time_ddhhmm |
| 36 | 4 | wind_direction_deg |
| 40 | 4 | wind_speed_x10 |
| 44 | 4 | wind_gust_x10 |
| 48 | 4 | visibility_scaled |
| 52 | 4 | qnh_scaled |
| 56 | 4 | payload_crc32（IEEE CRC-32） |
| 60 | 4 | header_crc32（覆盖 0..59） |

存在位：

| bit | 字段 |
|---:|---|
| 0 | time |
| 1 | wind direction |
| 2 | wind speed |
| 3 | wind gust |
| 4 | visibility |
| 5 | QNH |

flags：

- bit 0..1：能见度单位，0=m，1=SM×100，2=KM×10
- bit 2..3：风速单位，0=KT，1=MPS
- bit 4：QNH 单位，0=hPa×10，1=inHg×100
- bit 5：能见度下界 `P`
- bit 6：能见度上界 `M`

帧按到达顺序连续追加，`offset` 是归档文件内偏移，`length = 64 +
payload_length`。因此相邻区间天然不交叠，回读不做尾部补齐。

## 4. 定位索引 `WIX1`

`PREFIX.wxi` 为权威定位表，文件头 32 字节，随后每条到达固定 80 字节。即使通报
被挂起或拒绝，也保留一条索引记录，从而保持 `arrival_seq` 与到达顺序一一对应。

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 4 | status：0=archived，1=pending，2=rejected |
| 4 | 4 | reason code |
| 8 | 8 | arrival_sequence |
| 16 | 8 | frame_ordinal；非归档为 `UINT64_MAX` |
| 24 | 8 | offset；非归档为 `UINT64_MAX` |
| 32 | 8 | length；非归档为 0 |
| 40 | 4 | payload_crc32 |
| 44 | 4 | field_presence |
| 48 | 24 | 六个 int32 字段值 |
| 72 | 4 | flags |
| 76 | 2 | message_type |
| 78 | 2 | reserved |

查询任一到达只读取头部和一条 80 字节记录，不重写归档。帧序号索引 `PREFIX.wxf`
是可选加速文件；未生成时读取器扫描 `WIX1` 找到对应 `frame_ordinal`。

可选的 `PREFIX.offsets.jsonl` 每行是紧凑定位表：

```json
{"f":0,"a":0,"o":0,"l":109}
```

其中 `f=frame_ordinal`、`a=arrival_seq`、`o=offset`、`l=length`。可随时由索引
导出，不触碰归档：

```bash
./build/wxarchive export-offsets \
  --arrival-index run.wxi --output run.offsets.jsonl
```

## 5. 挂起与拒绝

- `complete=false`：决策为 `pending_continuation`，原因
  `truncated_at_boundary`。正文不写入归档，调用方补齐后可重新提交。
- `source_start/source_end` 与正文长度不一致：`boundary_length_mismatch`，
  决策为 `rejected_uncodable`。
- 数值字段非标准、越界、重复或单位冲突：拒绝整条，字段原因写入
  `PREFIX.dispositions.jsonl`。
- 单条待续或拒绝不会中止批次；后续通报仍按原顺序归档。

`PREFIX.dispositions.jsonl` 默认只列待续和拒绝项；正常归档项的决策、字段和区间
由 `WIX1` + `WXF1` 帧头提供。

## 6. 修订归属

所有完整且可编码的到达都会形成不可变帧。修订归属是独立叠加层，不删除、重排或
覆盖旧帧；因此“被替换”的修订仍可按其 `arrival_seq` 审计，而塔台读取权威修订时
使用 `accepted_arrival_seq`。

排序键：

1. `message_id` 字典序；
2. 修订类别：有序修订、不可排序修订、缺失修订；
3. 有序修订按数值降序；
4. 同修订值按到达序号升序，先到者接受。

修订值接受十进制整数、字母 A..Z 序列，以及 `REV12`/`R12` 形式；前导零归一化。
缺失修订不是静默丢弃：若没有带修订的到达，首个缺失项为
`accepted_missing_revision`；若存在带修订项，则缺失项为
`unversioned_superseded`。

`PREFIX.revisions.jsonl` 每个 `message_id` 一行：

```json
{"schema":"wx-revision-group/v1","message_id":"EDGE-REV","arrival_count":4,
 "first_arrival_seq":2,"accepted_arrival_seq":3,"accepted_frame_ordinal":1,
 "accepted_revision":"3","accepted_revision_class":"ordered",
 "revision_presence":"present",
 "arrivals":[[2,"1",5,0],[3,"3",0,1],[4,"2",6,0],[5,"3",3,0]]}
```

`arrivals` 数组元素依次为：

1. `arrival_seq`
2. 归一化修订值或 `null`
3. 归属代码
4. `1` 表示该帧为权威回读，`0` 表示对权威回读无影响

归属代码：

| code | 含义 |
|---:|---|
| 0 | `accepted` |
| 1 | `accepted_missing_revision` |
| 2 | `accepted_unorderable_revision` |
| 3 | `duplicate_revision_identical` |
| 4 | `duplicate_revision_conflict_first_wins` |
| 5 | `superseded_by_higher_revision` |
| 6 | `stale_lower_revision_ignored` |
| 7 | `unorderable_revision_ignored` |
| 8 | `unversioned_superseded` |
| 9 | `duplicate_unorderable_revision_identical` |
| 10 | `duplicate_unorderable_revision_conflict_first_wins` |
| 11 | `other_unorderable_revision_ignored` |
| 12 | `duplicate_missing_revision_identical` |
| 13 | `duplicate_missing_revision_conflict_first_wins` |

## 7. 资源与确定性

- 追加路径只做解析、编码和有界队列入队；后台写线程顺序写归档帧和紧凑日志，
  偏移表、处置清单、修订报告在封批时从日志展开。
- 修订排序采用有界内存外部排序，默认块 8 MiB；临时文件优先放在 `/dev/shm`，
  避免业务归档文件系统写回抖动。也可用 `--work-dir` 指定。
- 归档、索引和正文不回读进常驻内存；10 万与 30 万条实测进程峰值 RSS 均约
  13 MiB，基本不随条数增长。
- 同一输入顺序、同一构建下，帧、索引、偏移表和修订报告确定一致。
- `summary.elapsed_ns` 是整批墙钟；`max_append_ns` 是逐次 `append()` 的线程 CPU
  耗时，用来排除共享机器调度噪声；同时给出 `max_append_wall_ns` 供现场复核。
- 验收对 10 万/30 万条各运行 3 个独立进程轮次，取耗时中位轮判定吞吐、尾耗时
  和规模比；原始三轮读数保留在报告的 `metrics.performance_rounds`。
