# 陶瓷釉色批次前缀分组内核

本目录交付一个仅依赖 C++17 标准库的本地分组比对内核、确定性语料生成器、与内核无关的 Python 标准库参考实现，以及可重复运行的验收脚本。它解决变长无符号整型编码序列的稳定前缀族分组、逐批次账目、序号冲突定位、归约统计、乱序/分片不变性和性能内存核验。

基线仓库只包含题面 `README.md` 与任务元数据，没有附带语料或参考结论。因此本工程按业务要求第 7 条自带固定种子语料、独立参考结论和说明；所有阈值均由 `tools/acceptance.py` 在同一语料和同一套参考上重新测量。

## 快速运行

```bash
cd glaze_kernel
make acceptance
```

从仓库根目录也可以运行：

```bash
make acceptance
```

验收会完成：

- 使用 `/usr/bin/g++`（若默认 `g++` 是失效包装器，Makefile 会回退到 `/usr/bin/g++`）以 `-std=c++17 -O3` 构建；
- 运行 C++ 单元测试和 ASan/UBSan 手工检查所需的核心断言；
- 生成 `smoke`、`edge`、`correctness`、`order`、`perf` 与两档四倍内存语料；
- 用 Python 朴素实现生成 `reference.json`；
- 比较 C++ 内核与独立参考的批次、组、冲突和摘要；
- 生成乱序、逆序、轮询分片和范围分片输入并比较；
- 运行 201 次基准调用（31 次预热），输出 p95 与同轮吞吐；
- 用 `os.wait4`、内核 `/proc/self/status` 和 `/usr/bin/time -v` 交叉测量峰值 RSS 与四倍增幅；
- 写入 `artifacts/acceptance/acceptance-report.json` 和 `ACCEPTANCE_REPORT.md`。

只构建和运行单元测试：

```bash
make test
./build/glaze_tests
```

对已生成的代表性语料手动运行：

```bash
cd glaze_kernel
python3 tools/generate_corpus.py \
  --profile correctness --out-dir corpus/representative --seed 12703 --no-variants
python3 tools/reference.py \
  --input corpus/representative/corpus.glz \
  --output corpus/representative/reference.json
./build/glaze_group run \
  --input corpus/representative/corpus.glz \
  --out-dir /tmp/glaze-demo
python3 tools/compare_results.py \
  corpus/representative/reference.json /tmp/glaze-demo/canonical.json
```

版本化的小语料与参考已放在 `corpus/representative/`，其中 `kernel-result/` 是一次零差异样例输出。

## 输入格式 GLZ1

语料使用小端二进制容器，便于高性能逐编码读取和随机读取冲突码：

- 64 字节文件头：魔数 `GLZ1`、版本 `1`、头长度 `64`、flags、`cutoff`、种子、批次数、编码总数和保留字段；
- 每个批次一条记录：`u64 batch_id`、`u32 length`、`u32 reserved`，随后是 `length` 个 `u32` 编码；
- 内核校验魔数、版本、头长度、记录数、编码总数和每条记录长度，不会跳过逐编码统计。

一个 CLI 可接收多个 `--input` 分片；分片按命令行顺序摄入，但最终结果只取决于批次号和编码序列，因此不同切分与提交顺序不影响结论。

## 分组口径

规范策略名是 `lexicographic_prefix_gap_v1`，默认 `cutoff=4`，可通过 `--cutoff` 调整。该口径是随语料和独立参考一起固定的可审计契约：

1. 所有批次按 `(编码序列的无符号整数字典序, batch_id 升序)` 稳定排序；同值序列按批次号定位。
2. 计算相邻序列的 LCP。
3. 若相邻 LCP 达到 `cutoff`，或较短序列是较长序列的完整前缀（`LCP == min(length)`），则不切组；否则在该相邻位置切分前缀族。
4. 组 ID 按规范排序分配为 `PF-0001`、`PF-0002`……，不依赖摄入顺序、文件分片顺序或哈希随机化。
5. 组 LCP 是组内全部序列的公共前缀长度，等于规范排序首条与末条的 LCP。

生成器构造的主语料中，每个种子前缀族有唯一标记码和较长共享主干，族内 LCP 远大于 cutoff，族间首码不同；`edge` 语料另含完全相同短序列、前缀链、零值、`UINT32_MAX` 和长至 20,000 编码的批次。

## 账目与输出

`glaze_group run --out-dir DIR` 写出：

- `canonical.json`：完整规范结果，schema 为 `glaze-prefix-family-canonical/v1`；
- `batch_accounts.jsonl`：逐批次 JSON 账目；
- `batches.csv`：逐批次排序位置、组 ID、组 LCP、长度、编码和、最小/最大值、批内重复统计、锚点 LCP 与首个冲突；
- `groups.csv`：每组批次列表、公共前缀、规模、长度分布、组归约、精确序列数和完全同序列额外批次数；
- `batch_conflicts.csv`：每个批次相对组内规范锚点的首个序号冲突、位置、序数、冲突类型和双方编码；
- `group_conflicts.csv`：组 LCP 处的扁平化冲突侧清单，逐行给出冲突状态、编码和涉及批次；
- `batch-observations.csv`：每批次一行的规模、摄入处理纳秒和处理后 RSS；
- `run-summary.json`：总批次数、编码总数、整批分析耗时、峰值 RSS、观测行数和批处理耗时分位。

冲突分两层：

- 批次级 `first_conflict`：该批次与组内规范锚点的第一个序号差异，类型为 `code_mismatch`、`batch_sequence_ended` 或 `anchor_sequence_ended`；
- 组级 `conflict`：在组 LCP 位置汇总所有编码状态或 `END` 状态、对应编码和涉及批次，便于直接定位需复核的序号。

归约同时保留批内和组内口径：`code_sum` 使用 128 位累加后以十进制整数输出；`min_code`、`max_code`、`distinct_codes`、`duplicate_excess` 和 `duplicate_value_count` 均逐编码计算；组级还给出 `exact_sequence_count` 与 `duplicate_sequence_extra`，确保多条完全相同序列的稳定性不依赖修改归约值。

## 实现与资源特征

- `src/kernel.cpp`：GLZ1 流式读取、逐编码归约、开放寻址去重、紧凑有序兄弟链 Trie、迭代字典序遍历、规范分组、LCP/冲突和账目生成。
- `src/report.cpp`：确定性 JSON/CSV/JSONL 序列化。
- `src/main.cpp`：多输入 CLI 与运行摘要。
- `src/bench.cpp`：同语料重复调用基准，输出最近秩 p50/p95/p99、max、聚合吞吐和峰值 RSS。
- `tests/test_kernel.cpp`：相同序列稳定性、长短前缀族、乱序不变性、前缀链、极值和冲突断言。
- `tools/generate_corpus.py`：固定种子语料、清单、说明、乱序/逆序/分片变体。
- `tools/reference.py`：独立朴素排序与 LCP 真值，并生成 `reference-notes.md`。
- `tools/compare_results.py`：按批次号/组号对齐，输出差异路径和受影响批次计数。
- `tools/acceptance.py`：端到端验收与报告生成。

内核不为每个批次长期保存编码向量；编码在单次读取后进入归约和 Trie，冲突码按需通过文件 `pread` 读取。Trie 使用紧凑节点和有序子节点链，避免为每个编码建立重型哈希节点。观测文件每批次仅一行固定 schema，基准调用次数固定，不产生随编码数或重复运行无限增长的事件流。

## 最近一次本机验收结果

环境：WSL Ubuntu 26.04、Linux 6.18、Intel Core i7-14650HX、24 CPU、约 7.8 GiB 内存、`g++ (Ubuntu 15.2.0-16ubuntu1)`、`-O3 -std=c++17`。完整机器结果见 `artifacts/acceptance/acceptance-report.json`。

| 检查 | 结果 |
|---|---:|
| 五个功能语料批次/组/冲突字段差异 | 全部 0 |
| 大规模参考核对 | 1,000 批/8,304,152 编码与 4,000 批/33,237,053 编码均 0 差异 |
| 乱序、逆序、轮询分片正/逆序、范围分片 | 全部 0 差异 |
| 重复运行 `canonical.json` SHA-256 | 相同 |
| 性能语料 | 1,600 批 / 64 组 / 1,305,125 编码 |
| 最终完整验收基准 p95 / p99 / max | 20.724 / 23.979 / 37.902 ms |
| 多次复跑 p95 区间 | 约 20.7–32.1 ms（阈值 40 ms） |
| 最终同轮聚合吞吐 | 72,755,558 编码/s（阈值 2,000,000；多次约 50–73 M） |
| 内存基础档 | 1,000 批 / 8,304,152 编码；27,936 KiB |
| 四倍档 | 4,000 批 / 33,237,053 编码；30,856 KiB |
| 四倍 RSS 比值 | 1.105（限制 1.30） |
| 峰值 RSS 绝对限制 | 30,856 KiB < 262,144 KiB |
| ASan + UBSan 单元测试与 edge 语料 | 无报告，结果仍零差异 |

这些测量在同一机器、同一固定语料和同一验收脚本下取得；本机同时运行其他并行任务，因此尾延迟会有波动，但所有已保存的完整验收轮次 p95 均低于 40 ms，内存比值也有明确余量。最终报告由加入 `group_conflicts.csv` 后的源码重新生成。

## 重新核验

```bash
make clean && make acceptance
```

验收报告中的 `checks.correctness.*.report`、`checks.order_invariance.variants`、`checks.performance` 和 `checks.memory` 保存了可直接复核的计数、分位、路径和原始测量值。
