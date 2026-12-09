# 浮标遥测归档卷格式（BUOYARC v1）

本格式由本任务自建，全部整数小端序，代码仅使用 C++17 标准库。
参考实现：`src/core/format.*`、`src/core/codec.*`。

## 1. 卷整体布局

```
VolumeHeader 固定 64 字节
Extension（headerExtLen 字节）
  BuoyTable      buoyCount × 12
  SlotTable      slotCount × 20
  SharedDict     u32 count + DictEntry[]
  MemberDir      u32 count + DirEntry[]（每项 44 字节）
MemberFrame[memberCount]  按目录 offset/size 顺序拼接
```

VolumeHeader：

| 偏移 | 长度 | 字段 |
|---:|---:|---|
| 0 | 8 | 卷魔数 `BUOYARC1` |
| 8 | 4 | version=1 |
| 12 | 4 | 固定种子（默认 20261209） |
| 16 | 4 | flags |
| 20 | 4 | buoyCount（浮标数 B） |
| 24 | 4 | slotCount（时段表长度 S） |
| 28 | 4 | memberCount=M=B×S（每成员=一个浮标的一个时段） |
| 32 | 4 | sharedDictCount=D |
| 36 | 8 | baseTimeSec（slot 0 起点，UTC 秒） |
| 44 | 4 | slotDurationSec=3600 |
| 48 | 4 | headerExtLen |
| 52 | 12 | 保留零 |

- BuoyEntry（12B）：`u32 buoyId` + `char code[8]`。
- SlotEntry（20B）：`u32 slotId` + `i64 startSec` + `i64 endSec`。
- DictEntry：`u32 slot` + `u16 phraseLen` + `phrase[phraseLen]`（字典短语为原始字节串）。
- DirEntry（44B）：
  `u32 uid, buoyId, slotId, flags; u64 frameOffset, frameSize;
   u32 payloadDeclLen, blockCount, crc32`。
  `uid` 为全局成员序号（切分重建分片卷时保留），`frameOffset` 为帧首在卷内的绝对偏移。

成员按 `uid = slotId*B + buoyIndex` 排列，即时间优先、同时段内按浮标编号。

## 2. 成员帧

```
FrameHeader 32 字节
  char magic[4] = "BMF1"
  u32 frameLen        // 整帧字节数（含帧头）
  u32 payloadLen      // 长度前缀：其后载荷区字节数（“成员内长度前缀”）
  u32 blockCount
  u32 localDictCount
  u32 frameCrc32      // 对载荷区的 CRC32(ISO-HDLC)
  u32 headerFlags     // bit0=含本地字典覆写
  u32 reserved
Payload = LocalDictSection + Block[]
LocalDictSection = u32 count + DictEntry[count]   // 同名槽本地覆写共享表
Block = BlockHeader(8B) + bitBytes
BlockHeader = u32 blockLen（含本头） + u16 blockId + u16 bitLen（有效比特数）
```

帧内块 `blockId` 从 0 开始：**block 0 为主记录块**，解码后得到 26 字节核心记录；
其余块为样本序列块。块偏移 `block_offset` 定义为块首相对成员帧首字节的偏移。

## 3. 内层比特流 token 链

比特按低位先打包；token 链以 END 结束：

| token | 线位序列（流顺序） | 含义 |
|---|---|---|
| LITERAL | `0` + 8 bit 字节 | 原始字节 |
| DICTREF | `10` + 16 bit dictSlot | 引用字典槽 |
| END | `11` | 链结束 |

`chainPos` 为 DICTREF/LITERAL token 在链中的序号（END 不计）；`refSeq` 为块内第几个 DICTREF。

核心记录 `TLR1`（26B）：
`char[4]="TLR1"; u32 buoyId; i64 timestampSec; i32 waveHeightMm(毫米);
i32 windSpeedDmps(0.1 m/s); u16 sampleCount`。
样本块承载 `sampleCount` 个 `(i32 waveMm, i32 windDmps)`，每 320 原始字节分一块。

## 4. 字典解析与越界判定

对每个 DICTREF（槽 `s`）按成员作用域解析：

1. 成员本地字典存在 `s` → `resolution=local`（本地覆写优先，即使与共享表同名）；
2. 否则归档共享表存在 `s`（`0..D-1`）→ `resolution=shared`；
3. 两者都不存在 → `resolution=oob`，输出越界引用证据
   `(uid, block_index, block_offset, chain_pos, ref_seq, dict_slot, abs_offset)`。

因此“合法共享/本地覆写”与“越界到不存在槽”的区分在覆写前后都成立：
覆写只改变该成员内同名槽的展开短语，不改变槽是否存在；越界槽一律 ≥ D。

## 5. 缺陷类别与检测

| 注入类别 | 生成方式 | 内核判定 |
|---|---|---|
| `bad_magic` | 覆写帧首 4 字节为 `C0 DE CA FE` | 魔数不符 → 拒收 |
| `length_prefix_mismatch` | 仅把帧头 `payloadLen` 加 11..63 | 与 `frameLen-32` 不自洽 → 拒收 |
| `bitstream_truncated` | 从最后一块比特区尾部切去 4..(bitBytes) 字节，帧头字段不变 | 块越界/比特读不到 END → 拒收 |
| `dict_ref_out_of_bounds` | 在样本块链中插入指向 `D+8..D+127` 的 DICTREF | 结构完整、主记录可解；登记越界位置并标记 `retransmit_dict` |

规划器还把畸形成员组织成极大连续游程（长度 2 或 6），并在 6 档、B=6 的方案中
放置与时段边界对齐的整槽连续损坏（产生 `mark_missing` 时段与跨槽恢复起点）。

## 6. 可信判定与账目语义

成员状态：`ok`（完整可采信）/ `retransmit_dict`（有越界引用，主字段仍输出）/
`rejected`（硬畸形，不输出字段，带类别与位置）。

时段权重 `weight = ok 成员数 / 该时段成员总数`（每浮标等权）：
- `usable`：`weight ≥ 0.75`，参与 `usable_intervals.csv` 的连续区间；
- `degraded`：`0 < weight < 0.75`；
- `missing`：`weight = 0`。

`action_list.csv` 收录所有含非 `ok` 成员的时段：`credible==0` → `mark_missing`，
否则 → `retransmit`，并给出类别计数、成员 uid 清单。

连续硬损坏游程的恢复起点：游程结束后第一个 `status=ok` 成员所属时段的
`slot_start_ts`（以时段时刻给出，不是成员序号）。

## 7. 切分投喂

- 成员切分：把目录成员下标均分为 4/16/64 份，每份重建为自包含分片卷
  （复制卷头/浮标表/时段表/共享字典，目录仅含该片成员且保留原 `uid`）。
- 字节切点：给定任意绝对字节切点（含落在帧内部的中点切点），按“帧首所在字节区间”
  把每个成员分配给唯一分片，再重建自包含分片卷；切点清单写入 `split_manifest.json`。
- 各片经同一 `buoy-kernel process` 处理，合并 `events.csv` 后由
  `buoy-kernel aggregate` 重算全部视图，与整卷输出做逐条语义比对。
  注：`abs_offset` 是投喂文件内坐标，分片与整卷不同；跨切分稳定键为
  `(uid, block_index, block_offset, chain_pos)`。
