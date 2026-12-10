# 架构与正确性论证

## 分层

```
tools/
  chess_gen        确定性语料生成（满规模/故障/四类边界/mini）
  chess_bench      单形态场景：指标 JSON + 进程峰值 RSS（每形态独立进程）
  chess_acceptance 全量验收驱动：等价性/隔离/边界/账目 + 派生子进程跑 bench 门限
  chess_cli        工程入口：run（落账目/审计）与 query（祖先路径）
src/ + include/chessstream/
  protocol   UTF-8 严格校验、转义感知切分/反转义、eval/标识文法、CRC32、JSON
  model      BranchState / RejectReason / NodeData / BranchOutcome / Incident
  store      只追加的 TreeStore：完整分支提交、父链/分叉、祖先路径、规范快照与逐节点 diff
  receiver   流式状态机（行分帧 + 单活跃分支 + 拒收重同步 + EOF 唯一收束）
  scheduler  十种到达/切分形态（整段/逐字节/半标记/UTF-8 中部/转义中部/交界/突发大块/高频小块/64KiB 批块/交错）
  runner     场景执行、计时埋点、检查点前缀闸门、outcome 对比、百分位/RSS
  generator  确定性语料与计划（含故障注入与字节区间回填）
  ledger     紧凑 JSONL 账目、定长二进制账目、审计/事件 JSONL
tests/       GoogleTest 50 个用例（协议/树/十形态等价/每字节前缀/故障隔离/边界/账目/性能）
```

## 为什么任意切分等价

切分只决定 `feed()` 的字节边界；`Receiver` 维护一个跨块的行累积缓冲，
完整行（含 LF）才送入同一个 `processLine` 状态机。块边界可以落在：

- 标记 token 内部（`BR|`、`E|`、`N|`）：残片留在缓冲，下块拼齐；
- 多字节 UTF-8 序列中部：字节级缓冲拼齐后才做严格 UTF-8 校验；
- 转义序列中部（`\` 与目标字符分块）：拼齐后才反转义；
- 行/分支交界：LF 分帧天然处理。

整段一次处理就是 `ChunkScheduler::Whole` 的单块场景；所有形态复用同一
状态机与同一套绝对偏移，因此终态、归属、路径、偏移逐字段一致。验收在
27 MiB 语料上对九种形态做规范树逐节点 diff（missing/misattached/
duplicate/field/extra 全部为 0），并在每形态约 20 个均匀检查点上用
“已读 R → 应可查询分支集合 = confirmOffset ≤ R”的前缀闸门核对增量树；
小语料还有逐字节前缀（每个 R）与全部 UTF-8 内部切点的穷举测试。

## 线性复杂度与内存

早期“每行 erase 前缀”的写法在单个大块到达时会对残余缓冲反复 memmove，
复杂度退化为 O(n²)（实测 28 MiB 整段仅 0.58 MiB/s、末分支确认等待
46 s）。当前实现用 `consumed_` 游标线性扫描，仅在已处理前缀足够大且
占主导时做一次摊销压缩，总拷贝 O(n)。实测（Release，本机 24 核）：

| 形态 | 吞吐 | complete 等待 p95 | work p95 | 子进程峰值 RSS |
| --- | --- | --- | --- | --- |
| whole（单块 27 MiB） | ~78–127 MiB/s（随整机负载） | 不门控（块内累积等待） | 0.13 ms | 103 MiB |
| batch64（64 KiB 块，口径） | ~110–132 MiB/s | 0.58 ms | 0.14 ms | 76 MiB |
| small_blocks（128 B–2 KiB 高频） | ~122–147 MiB/s | 0.04 ms | 0.04 ms | 76 MiB |
| burst（256 KiB–2 MiB 突发） | ~122–140 MiB/s | 13.5 ms（限 200） | 0.09 ms | 78 MiB |
| byte_at_a_time（2835 万次单字节） | ~28 MiB/s | 0.03 ms | 0.03 ms | 76 MiB |
| utf8_split（1576 万个字符中部切点） | ~38–44 MiB/s | 0.04 ms | 0.04 ms | 196 MiB |
| marker/boundary/escape | ~111–136 MiB/s | ≤0.03 ms | ≤0.03 ms | 77–83 MiB |

门限（题面）：整批 ≥ 8 MiB/s、确认 p95 ≤ 120 ms、RSS ≤ 384 MiB；
突发大块可退让到 ≥ 5 MiB/s、p95 ≤ 200 ms。所有门限均有数量级余量。

延迟口径有两个，报告同时给出：

- `wait`：从承载终态标记的那次 `feed()` 开始到该分支提交可查询的墙钟
  时间（块内等待，反映“大块到达时单分支确认变慢”的故障模式）；
- `work`：该次 feed 耗时按同批终态数摊销到每个分支的处理成本。

题面 120 ms 口径对应接收侧分块批处理（`batch64`/`small_blocks`），
200 ms 口径对应 `burst`；单块 whole 的 wait p95 天然接近整段解析时长，
不作为分块确认时延门限（其 work p95 与吞吐仍满足要求）。

内存上，完整树只保存一份紧凑节点（字符串为真实文本），规范快照只复制
节点字段、祖先路径仅存键序列（避免按路径二次复制长中文文本造成的
平方级膨胀）；审计/账目流式落盘或定长紧凑记录。性能/RSS 门限由
`chess_acceptance` 派生的**独立 `chess_bench` 子进程**测量，避免验收
驱动自身保留多份语料/树造成的高水位干扰；子进程 JSON 写入
`artifacts/runs/bench_<mode>.json`。

## 畸形隔离与唯一终态

状态机任一节点校验失败即把活跃分支标记为 `REJECTED`（首个原因与字节
区间永久保留），随后跳过该分支残余帧直到匹配 `E` 收束；若拒收期间遇到
下一个 `BR` 或 EOF，也在边界处收束。被拒分支不进入 `TreeStore`，
因此不可能被推送为完整分支；相邻分支的提交、归属与路径完全不受影响
（故障语料中 80,348 个干净节点全部交付，与计划逐节点一致，相邻分支
断言通过，且故障流在 byte/boundary/burst 下与整段 outcome 完全一致）。

`finish()` 幂等；仍活跃的分支唯一收束为 `PENDING`
（`TRUNCATED_MISSING_END`），不产出第二个终态。

## 回查与配送账目

- `BranchOutcome` / `IncidentRecord` 提供原因码 + 类别 + 字节区间 +
  最后已交付节点；`branch_audit_*.jsonl` 与 `incidents_fault.jsonl`
  落盘，使展示端能区分上游缺片段还是接入环节拒收。
- `delivery_ledger_*.jsonl` 每分支一条（标识/最终态/祖先路径根），
  2700 条约 154 KiB ≤ 256 KiB；`binary_ledger_*.bin` 为 40 B/条的
  定长机器账目。
