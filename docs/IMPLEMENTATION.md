# 湿地生态巡检瓦片记录块校验内核

## 交付内容

- `src/tilecheck.cpp`：原生 C++17 批量校验内核，提供 `check` 与 `adapt` 子命令。
- `src/baseline.cpp`：独立的逐块整文件顺序基线，用于吞吐和 RSS 对比。
- `src/measure_runner.cpp`：小型原生测量启动器，通过 `wait4` 采集子进程耗时和峰值 RSS。
- `include/tilecheck/`：格式契约、CRC32-IEEE 与 JSON 序列化。
- `tools/build_corpus.py`、`tools/build_adaptation_probe.py`：确定性本地语料生成器。
- `tools/reference_check.py`：不依赖 C++ 内核的独立 Python 参考校验器。
- `tools/compare_accounts.py`：按 `block_id` 逐字段比较内核账目与参考结论。
- `tools/run_correctness.py`：全清单、顺序、切分、线程数和重复一致性检查。
- `tools/benchmark.py`、`tools/memory_check.py`、`tools/check_stability.py`：性能、内存和波动测量。
- `tools/run_sanitizers.py`：ASan/UBSan 编排。
- `scripts/run_acceptance.sh`：一键复现全部验收。

## 二进制格式契约

语料使用 `wetland-tile-block-v1` 小端格式：

| 偏移 | 长度 | 字段 | 说明 |
|---:|---:|---|---|
| 0 | 8 | magic | 固定 `WTLTBLK1` |
| 8 | 2 | version | 固定 1 |
| 10 | 2 | header_len | 完整块头长度，包含保留填充，必须 `>=64` 且 4 字节对齐 |
| 12 | 4 | flags | 保留，当前为 0 |
| 16 | 4 | cycle_id | 巡检周期数字标识 |
| 20 | 4 | station_id | 观测站数字标识 |
| 24 | 8 | period_key | 周期键 |
| 32 | 4 | entry_count | 条目数，验收语料包络为 1..4096 |
| 36 | 4 | entry_offset | 条目区起点，必须等于 `header_len` |
| 40 | 4 | checksum_algorithm | 1 表示 CRC32-IEEE |
| 44 | 4 | reserved | 保留 |
| 48 | 8 | block_sequence | 块序号 |
| 56 | 8 | created_unix | 生成时间戳 |
| 64..header_len |  | header padding | 零填充，仍参与 CRC |
| header_len... | 变长 | entries | 每条为 `u32le length` + `length` 字节负载 |
| EOF-4 | 4 | tail_crc32 | 对块尾前全部字节计算 CRC32-IEEE |

条目负载长度合法范围是 `1..65536`。生成语料覆盖 1 字节到 64 KiB，并在宽幅批次中同时包含两端。

## 结论与定位口径

内核输出的 `verdict` 与独立参考使用同一语义：

- `ok`：块头适配、条目边界、条目计数和尾部 CRC 全部通过。
- `checksum_mismatch`：结构边界完整但尾部 CRC 不一致；`error_offset` 为尾部校验字段起点，`error_record_index=0`，`segment=tail_checksum`。
- `entry_length_out_of_range`：长度前缀值不在 `[1,65536]`；偏移为该长度前缀首字节，记录序号为当前条目（从 1 开始）。
- `truncated`：读取固定头、长度前缀、负载或尾部时遇到 EOF；`error_offset` 等于观测文件长度，记录序号为正在解析的条目；块头或块尾级截断使用 0。
- `adaptation_incompatible`：magic、版本、`header_len`、`entry_offset`、计数包络或算法字段无法支持 v1 解释；输出首个失效字段偏移和有序 `adaptation.reasons`。

完好块的 `error_offset`、`error_record_index` 和 `segment` 为 JSON `null`。每个结果还包含 `declared_entry_count`、`checked_entry_count`、存储/计算 CRC、完整适配字段和可复核消息。

## 外部进程调用

构建：

```bash
./scripts/build.sh
make asan
```

生成语料与参考：

```bash
python3 tools/build_corpus.py --root . --seed 20261210
python3 tools/build_adaptation_probe.py --root . --seed 20261210
python3 tools/reference_check.py \
  --manifest corpus/manifests/main-sorted.jsonl \
  --output corpus/reference/main-sorted.jsonl
```

批量校验并写逐块账目和批运行观测：

```bash
./build/tilecheck check \
  --manifest corpus/manifests/main-sorted.jsonl \
  --root . \
  --accounts results/kernel/main-sorted.jsonl \
  --run-log results/run-observations.jsonl \
  --batch-id main-sorted \
  --jobs 12
```

首次接触新周期时先输出适配判定：

```bash
./build/tilecheck adapt \
  --manifest corpus/manifests/adaptation-probe.jsonl \
  --root . \
  --output results/adaptation/adaptation-probe.jsonl \
  --jobs 12
```

清单是 JSONL，每行至少包含 `block_id` 与 `path`；相对路径相对于 `--root`。内核按清单顺序输出账目，工作线程只领取不同块并把结果写入对应下标，因此完成顺序、线程数和调度次序不会改变逐块字段。

## 性能与内存设计

- 内核不把整批块载入内存；清单只保存最多数百个小块元数据。
- 每个工作线程一次只处理一个块，使用 4 KiB 固定分块流式读取并增量计算 CRC；单条负载最大 64 KiB，也不需要整文件缓冲。
- 块间完全独立，使用原子下标分配任务；结果按输入顺序落盘。
- 默认并发为 `min(8, hardware_concurrency)`，验收脚本显式使用 12；可用 `--jobs 1` 做确定性对照。
- 基线 `tilecheck-baseline` 每次把单个块读入 `vector<uint8_t>`，随后顺序解析，不使用跨块并行。
- `tools/benchmark.py` 交替调用内核和基线，执行预热与 21 次测量；P95 使用最近秩法，吞吐使用所有重复的总字节除以总耗时。
- `tools/memory_check.py` 通过 `build/measure-runner` 的 `wait4.ru_maxrss` 采集真实子进程峰值 RSS，并比较主批次基线和 128→512 块扩展。

## 一键验收与证据

```bash
./scripts/run_acceptance.sh
```

流水线依次执行：构建、语料生成、全清单零差异核对、显式适配检查、ASan/UBSan、稳定性、性能基准、内存测量和报告汇总。

主要证据：

- `results/ACCEPTANCE_REPORT.md`：人读结论。
- `results/acceptance-summary.json`：机器可读总判定。
- `results/correctness-report.json`：全部清单、线程/重复检查及切分并集。
- `corpus/reference/*.jsonl`：独立参考结论。
- `results/kernel/*.jsonl` 与 `results/adaptation/*.jsonl`：内核逐块账目。
- `results/benchmark/benchmark.json`：21 次逐进程耗时、P95、吞吐和 RSS。
- `results/benchmark/memory.json`：RSS 比率和 128→512 增长。
- `results/benchmark/stability.json`：连续批次波动。
- `results/sanitizer-report.json` 与 `results/asan-*.stderr`：ASan/UBSan 结果。
- `results/run-observations.jsonl`：逐批固定大小运行记录。

## 已针对的归因现象

- 两次运行偏移不同：校验器是无共享可变状态的纯块函数，输出按清单下标排序；重复账目 SHA256 一致，乱序/逆序/切分/`--jobs 1/8/12` 均与同一参考零差异。
- 坏尾部被报完好：尾部 CRC 是强制阶段；结构完整但 CRC 不符会输出 `checksum_mismatch` 和尾部偏移。
- 截断时耗时/内存抬升：流式分块与边界短路避免按声明长度分配或扫描不存在数据；截断路径立即返回确定偏移和记录号。
- 换机器后结论/耗时变化：结论只依赖字节和契约，不依赖线程数、调度、时间或机器；耗时使用同机同工具链同顺序的基线对照，并记录环境和重复分布。
- 新周期无法判断结构：`adapt`/`check` 输出字段级适配状态与原因，拒绝静默套用单一解释。
