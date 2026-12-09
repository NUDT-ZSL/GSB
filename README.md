# GSB 岩土勘察剖面条目 · 分块接入采信内核 (`gsb-ledger`)

面向岩土勘察剖面条目入库前的分层核验：条目以 LF 分隔的 TSV 字节流读入，
每行字段为
`层号 \t 样本编号(UTF-8 多字节名称) \t 重复观测编号 \t 抽取权重 \t 有效标志 \t 若干数值字段`。
内核保证：**无论字节流按逐字节、半条、突发大块还是任意指定切点分块，
逐条采信/退回结论、判据字节区间、退回类别与分层累计账目都与一次性整块计算完全一致**。

只使用 Rust 标准库，无第三方 crate、无网络/外部服务；同时交付
单二进制 `gsb-ledger` 与库 `gsb_ledger`。

原始任务题面保存在 [`docs/TASK_PROMPT.md`](docs/TASK_PROMPT.md)。

## 构建与一键验收

```bash
bash build.sh                      # 定位 Rust 工具链并 cargo build --release
cargo test --release               # 10 个库单测 + 4 个集成契约测试 + doctest
python3 tests/test_contract.py     # 边界夹具 × 7 种切分 vs 独立整块参考（秒级）
bash scripts/run_verification.sh    # 完整矩阵：全部语料 × 6 类切分 + 性能/内存 + 随机切分 fuzz
```

`scripts/run_verification.sh` 产出（均在仓库内，原始大体量运行产物在
`target/verify-work/`，已被 `.gitignore` 忽略）：

- `reports/acceptance/acceptance-report.json` / `.md`：每项检查 PASS/FAIL 与实测数值；
- `reports/acceptance/diff-list.json`：要求 7 的差异清单（零差异时 `diff_count=0`）；
- `reports/acceptance/metrics-summary.json`：每个语料×切分的吞吐/块耗时/RSS；
- `reports/acceptance/fuzz-report.json`：60 个随机流 × 9 种切分共 540 次对照。

验收门槛（与题面一致，由 `tools/verify_matrix.py` 自动判定）：

- 任意切分下逐条裁决与账目同独立整块参考 **0 差异**；
- `standard` 语料 **逐字节档吞吐 ≥ 8 MiB/s**（2026-12-09  canonical 轮实测 **12.50 MiB/s**；
  同机多轮在 10.6–19.5 MiB/s 间，余量充足）；
- `adverse` 语料的**记录中部切断**与**权重字段切断**两档（各 48 000 块样本）：
  p95 ≈ **0.0011 ms**、单次最大 **1.34 / 1.09 ms**，远低于 p95 ≤ 30 ms、max ≤ 120 ms；
- 进程峰值 RSS ≤ 输入总量 2.0×：memory-base（11 213 696 B）byte 档 **4 032 KiB（0.37×）**，
  memory-scaled（11 259 311 B，层 16→48）**7 660 KiB（0.70×）**，上限均约 21.9 MiB；
  三倍扩展的内存增幅 `(RSS_scaled-RSS_base)/RSS_base = 0.90 ≤ 1.5`（scaled/base=1.90）。
- 同轮 10 个语料 × 6 类切分 = **60 次内核运行全部与独立参考零差异**，
  标准语料 36 个 1 MiB 前缀快照与前缀整块账目零差异；随机 fuzz **60 流 × 9 切分 = 540 次零差异**；
  `scripts/run_verification.sh` 退出码 0，`acceptance-report.json` 为 **75/75 PASS**。

## 裁决语义（与独立整块参考 `tools/gsb_reference.py` 同口径）

记录边界只由 `\n` 决定；跨块的半行保存在内核待决缓冲中，到 LF 才整体裁决，
因此断在多字节名称中间或权重 token 中间都不会产生半条结论。

对每条完整记录按下列**固定优先级**产出唯一结论：

1. 流结束仍无 LF 的非空尾片段 → 退回 `cross_block_incomplete`（跨块残缺），
   `byte_start` 为该残缺记录的累计起始字节，`byte_end` 为流总字节；
2. 层号不是严格有符号整数，或不在策略 `[layer_min, layer_max]`（现策略 1..12；
   memory-scaled 为 1..48）→ `layer_out_of_range`（层号越界）；
3. 权重不能按精确十进制定点解析、`w ≤ 0` 或 `w > weight_max`(10.000，精确比较)
   → `invalid_weight`（权重非法；`0`、负数、`100`、`bad-weight`、`1.2.3` 均命中）；
4. `require_valid_flag=1` 且第 5 字段不是精确字节 `1` → `invalid_flag`（有效标志非法；
   边界夹具 `boundary.tsv` 第 9 行专门覆盖）；
5. 去重键为 `层号字节 + 0x01 + 样本编号字节`（策略 `duplicate_key=layer_sample`）。
   键已被**首次采信**的记录占用 → `duplicate_number`（重复编号），
   决策回带 `first_owner_seq/first_owner_byte_start`；
6. 否则采信：写入已入账集合与首次归属，累计层计数与抽样层计数。

要点：

- **首次采信归属**：只有通过前 4 项校验并首次出现的键才入账；坏记录不占用键，
  其后同键的合法记录成为首次采信归属（与“重复编号的首次采信归属”口径一致）。
- **抽样层**：由重复观测编号 `r` 与 `sampling_group_size=3` 计算
  `SL{floor((r-1)/3)+1:02d}`（r=1..3→SL01，4..6→SL02，7..9→SL03，10..12→SL04）。
  仅采信记录计入抽样层计数。
- **字节区间**：`byte_start` 为记录内容首字节绝对偏移；终止记录的 `byte_end`
  等于其 LF 的偏移（区间不含 LF），另有 `newline_offset`；尾残缺 `byte_end=流长度`。
  区间与切分方案无关，可回读原始报文定位。
- 每个退回决策都带类别码、中文类别名与字节区间，不存在无依据裁决。

## CLI

```bash
gsb-ledger run \
  --input artifacts/verification/standard/profile.tsv \
  --policy artifacts/verification/standard/policy.conf \
  --scheme byte \
  --decisions out/standard.byte.jsonl \
  --account   out/standard.byte.account.json \
  --metrics   out/standard.byte.metrics.json \
  [--block-size 1048576] [--cuts cuts.txt] \
  [--snapshots-out snaps.jsonl] [--snapshot-every-bytes 1048576]
gsb-ledger version
```

切分方案 `--scheme`：

| 方案 | 含义 |
| --- | --- |
| `whole` | 整个文件作为一个块（整块一次接入） |
| `byte` | 每字节一个块（最严格切分，吞吐门槛档；流式读取，不驻留全文件） |
| `half` / `半条` | 每条记录在内容中点切成两段 |
| `middle` / `record-middle` | 记录中部切断（常落在多字节字符中间） |
| `weight` / `weight-field` | 切点落在第 4 字段权重 token 内部 |
| `burst` / `突发大块` | 确定性 LCG 产生 64 KiB–~4 MiB 块并周期性插入 8 MiB 突发块 |
| `fixed` / `stream` | 固定 `--block-size`（默认 1 MiB）流式块 |
| `cuts` / `custom` | 按 `--cuts` 文件中的每行一个块结束偏移（u64）切分 |

输出：

- `--decisions`：JSONL，每行一条决策，字段含 `seq,terminated,verdict,category,
  category_code,category_zh,byte_start,byte_end,newline_offset,layer_text,layer,
  sample,repeat,weight_text,flag_text,sampling_layer,first_owner_seq,
  first_owner_byte_start,chunk_first,chunk_last`；
- `--account`：累计账目（各层/抽样层计数、分类退回计数、原始层文本观测、
  `accepted_sample_keys` 采信顺序键列表、`first_accept` 归属表、RSS/吞吐/块耗时）；
- `--metrics`：机读性能指标（`block_latency.p95_ms/max_ms` 等，
  `peak_rss_kb` 取自 `/proc/self/status` 的 `VmHWM`）；
- `--snapshots-out`：按字节里程碑写出增量快照（已到达前缀的累计计数与已入账键数），
  供流未结束时随时读出当前分层覆盖。

## 库接口

```rust
use gsb_ledger::{Ledger, Policy};

let policy = Policy::load(std::path::Path::new("policy.conf"))?;
let mut ledger = Ledger::new(policy);

// 任意块序列；也可用 feed_each(.., &mut |d| { ... }) 流式消费决策
let decisions = ledger.feed(&chunk, chunk_index);
let tail = ledger.finish();          // 流结束：尾残缺归类

ledger.accepted_count();             // 累计采信
ledger.accepted_by_layer();          // BTreeMap<i64,u64>
ledger.accepted_by_sampling_layer(); // BTreeMap<String,u64>
ledger.rejected_by_category();       // 五类计数（含 0 项）
ledger.key_table();                  // 已入账集合 + 首次归属（紧凑 arena+开放寻址表）
```

`tests/contract.rs` 演示了对边界夹具在逐字节/多组块大小/任意二分切分下的
结论与账目不变性，以及前缀快照与尾残缺起始位置。

## 独立整块参考与差异清单（要求 7）

[`tools/gsb_reference.py`](tools/gsb_reference.py) 是**独立于交付内核**的
Python 单遍整块实现（不调用 Rust 二进制），提供同 schema 的决策/账目与
`compare_decisions` / `compare_accounts` 比较器。`tools/verify_matrix.py`
对每个语料×切分逐项比对；一旦出现差异，`reports/acceptance/diff-list.json`
逐条给出 `corpus/scheme/seq/layer/layer_text/sample/byte_start/byte_end/
block_position(chunk_first,chunk_last)/field/direction/kernel_value/
reference_value`，可区分原始报文残缺与内核裁决偏移。比较器自带变异自测
（`diff-selftest` 检查项）证明差异清单能定位被篡改的裁决。

`tools/fuzz_splits.py` 用固定种子生成覆盖全部分支与多字节名称的随机流，
并施加随机切点文件（含 UTF-8 续字节位置、权重字段内切点）做数百次对照。

## 资源与性能设计

- 流式分帧：待决缓冲只保留当前未结束行（通常数百字节），不缓存整批、不保留全部决策；
  CLI 用 sink 即时序列化决策，单个超大块也不会堆积 `Vec<Decision>`。
- 去重表把键字节存入单一 arena，开放寻址槽位只存哈希/偏移/长度/归属，
  层数与样本编号规模三倍扩展时 RSS 增长受控（实测见验收报告）。
- 权重用精确十进制定点比较，避免浮点边界歧义；哈希为确定性 splitmix，无随机种子依赖。
- Release 开启 `opt-level=3`/`codegen-units=1`；`.cargo/config.toml` 指定
  `/usr/bin/gcc` 链接，绕开本机用户级失效的 `cc` 包装器。

## 目录

- `src/`：`lib.rs`（接口）、`ledger.rs`（分帧+裁决核心）、`keytable.rs`（紧凑去重表）、
  `policy.rs`、`decimal.rs`、`drive.rs`（切分方案/块计时/RSS）、`report.rs`（JSON 输出）、`main.rs`（CLI）；
- `tests/contract.rs`、`tests/test_contract.py`：契约测试；
- `tools/`：独立参考、矩阵验收、随机 fuzz；
- `scripts/run_verification.sh`、`build.sh`、`Makefile`：构建与一键验收；
- `artifacts/verification/`：题面提供的语料、策略与 `manifest.json`（验收输入）；
- `reports/acceptance/`：本轮 canonical 验收报告与差异清单。
