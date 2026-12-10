# SegmentLedger — 铺层超声载荷分段累计归约内核

面向复合材料试验室的定长二进制检测记录，按独立分段口径声明完成跨批次、乱序、
空分段与单记录分段的载荷累计和覆盖计数。工程仅依赖 C++17 标准库，使用 CMake
构建，并自带确定性语料生成器、独立 Python oracle、单元测试和端到端性能/内存验收。

题面只规定业务字段与语义，没有给出字节布局；本交付定义并实现
`SLR1` 28 字节定长记录格式和 `segment-ledger-declaration/v1` JSON 声明。
格式细节见 [`docs/protocol.md`](docs/protocol.md)，原始任务要求见
[`docs/task-spec.md`](docs/task-spec.md)，命令示例见 [`docs/usage.md`](docs/usage.md)。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

该脚本会：

1. 使用 `/usr/bin/g++-15` 配置 Release/LTO 构建；
2. 运行 C++ 单元测试；
3. 用固定种子重新生成 `artifacts/corpus/`（约 23 MiB，1400+ 文件）；
4. 运行 `tools/verify_acceptance.py`，用独立 Python 解析器重算真值并执行
   3800+ 项断言；
5. 输出 `artifacts/runs/acceptance-report.json`，退出码非 0 即验收失败。

仅重新运行独立验收器（需先构建和生成语料）：

```bash
python3 tools/verify_acceptance.py --root "$PWD" \
  --report artifacts/runs/acceptance-report.json
```

## 快速使用

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++-15
cmake --build build -j"$(nproc)"

# 生成确定性语料
./build/segment_ledger gen-corpus artifacts/corpus 20261210

# 按清单汇总多个批次（同一账本合并同名分段）
./build/segment_ledger aggregate \
  --declaration artifacts/corpus/scale_300k/declaration.json \
  --manifest artifacts/corpus/scale_300k/manifest_continuous.json \
  --out /tmp/scale300.json \
  --batch-summary /tmp/scale300-batches.jsonl \
  --summary-out /tmp/scale300-summary.json

# 高频逐批调用：每批加载并更新有界状态文件，封口后导出最终账目
./build/segment_ledger process \
  --declaration artifacts/corpus/edge/declaration.json \
  --batch-id EDGE-B0 --batch-sequence 0 \
  --input artifacts/corpus/edge/cross_batch/batches/batch_000000.bin \
  --state /tmp/edge.state --out /tmp/edge-b0.json
./build/segment_ledger seal \
  --declaration artifacts/corpus/edge/declaration.json \
  --state /tmp/edge.state --out /tmp/edge-final.json

# 对账候选账目；不符时输出码、方向、差值和可回查位置
./build/segment_ledger reconcile \
  --declaration artifacts/corpus/edge/declaration.json \
  --manifest artifacts/corpus/edge/manifest_whole.json \
  --candidate /tmp/candidate.json --out /tmp/diffs.json

# 内核重复调用吞吐/CV
./build/segment_bench \
  --manifest artifacts/corpus/scale_300k/manifest_whole.json \
  --rounds 31 --warmup 5 --out /tmp/bench.json
```

## 核心保证

- **唯一归属**：分段码只从声明集合建立一个槽位；记录出现未声明码立即报错，
  不会动态创建同名分段。跨批次、跨切分、乱序到达均累加同一槽位。
- **边界不丢弃**：声明中的空分段始终输出 `total=0,count=0`；单记录分段输出
  `count=1` 和精确位置；跨批断开的同名码合并全部批次。
- **精确数值**：载荷以 `load_milli`（载荷值 ×1000 的有符号整数）存储，
  内部使用 `__int128` 累加；JSON 中同时给出十进制字符串和三位小数字符串，
  避免浮点求和顺序影响。
- **流式有界内存**：28 字节定长记录按 64 KiB 缓冲解析，不保存记录数组；
  账本规模只随声明分段数增长。307,200 条记录的 CLI 实测峰值 RSS 约 4.6 MiB。
- **可回查差异**：每条分段保留首次/末次 `batch_id`、批次序号、记录序号和
  文件字节偏移；对账报告给出 `candidate_over_expected` /
  `candidate_under_expected` / `missing_candidate_segment` 等方向及带符号差值。
- **批次摘要有界**：`--batch-summary` 每个批次恰好一行，包含记录数、字节数、
  耗时和当前 RSS；汇总 JSON 给出 p50/p95/max 与吞吐，不展开逐条记录。
- **确定性**：所有语料由固定种子生成；同一配置重复输出逐字节一致；切分位置、
  声明顺序和声明排序规则变化后，按分段码归一化的累计量、计数和差异清单一致。

## 语料覆盖

- `artifacts/corpus/edge/`：手工边界集，2 个空段、2 个单记录段、跨两批断开的
  同名段和乱序字段；含整文件与 4 批清单。
- `artifacts/corpus/scale_4k/`：4,096 条，16 个 256 条批次及单文件口径。
- `artifacts/corpus/scale_300k/`：307,200 条，1,200 个 256 条批次及单文件口径；
  包含空段、单记录段和跨半程断开的同名段。
- `artifacts/corpus/determinism_30k/`：30,720 条同一记录集合，提供
  `equal_1024`、`fine_256`、`irregular`、`special_boundary` 四种切分，以及
  原序、逆序、确定性洗牌和 `code_asc` 四种声明顺序。

## 目录

```text
CMakeLists.txt
include/segmentledger/   模型、JSON、声明、账本、生成器接口
src/                     二进制编解码、声明解析、流式账本、语料生成
tools/                   segment_ledger CLI、segment_bench、独立 Python 验收器
tests/test_core.cpp      无第三方依赖单元测试
scripts/run_acceptance.sh 一键构建与验收
docs/                    协议、用法和原始任务说明
artifacts/runs/          验收报告与可复现运行产物
```

## 验收口径

`tools/verify_acceptance.py` 的性能门限使用全新 CLI 进程、41 轮小/大档交错调用
和固定 CPU 亲和；耗时包含进程启动、声明/清单解析、流式汇总与结果写出。内存门限
使用 CLI 自报的 `/proc/self/status` `VmHWM`。最近一次完整运行结果以
`artifacts/runs/acceptance-report.json` 和
`artifacts/runs/summary.txt` 为准；最近一次 `./scripts/run_acceptance.sh`
在本机输出 `ACCEPTANCE PASS`：3834 项检查全部通过，吞吐倍率 20.61×、
p95 延迟倍率 3.52×、max 延迟倍率 3.68×，300k 档峰值 RSS 4.56 MiB、
内存增幅 1.001×，重复吞吐 CV 2.96%。
