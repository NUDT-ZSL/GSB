# 社区设施服务平台流式快照原生接入内核

本仓库交付一个可被外部进程通过稳定 C ABI 高频调用的 C++17 原生内核，以及固定种子数据生成器、四类/五类切分方案、独立整段参考、一致性比对、性能/尾时延/内存记录和一键可重放报告。

一键运行：

```bash
bash scripts/run_replay.sh
```

主要产物：

- `reports/REPORT.md`：工程师可读的完整验收报告。
- `reports/replay_report.json`：逐配置指标、一致性差异、门槛判定和汇总证据。
- `reports/environment.json`：g++、CMake、pthread 编译运行检查和机器信息。
- `generated/`：固定种子流、切分计划、记录索引和独立参考结果。
- `reports/results/*.kernel.json`：内核在每个规模/切分配置下的完整结果。
- `reports/metrics/*.json`：吞吐轮次、分位延迟直方图、峰值 RSS。
- `reports/throughput_pair.json`：同一 `bench` 输入、同一回放进程内的逐字节与常规块双场景记录。
- `reports/external_calls.json` 与 `reports/external_latency_samples.csv`：Python `ctypes` 外部进程十万次调用、A/B 顺序交换和逐样本延迟。
- `reports/thread_stress.json`：直接使用 POSIX threads 的五万次原生 ABI 驱动记录。

## 目录结构

```text
include/facility_kernel/facility_kernel.h   # 稳定 C ABI
src/facility_kernel.cpp                    # 流式分帧、UTF-8 累积、去重聚合、JSON
src/generator.cpp                          # 固定种子生成器与切分计划生成器
src/replay.cpp                             # 逐配置回放、吞吐/延迟/RSS 驱动
src/chunk_plan.hpp                         # FKPLAN1 紧凑切分计划格式
tools/reference.py                         # 独立 Python 整段参考实现
tools/external_calls.py                    # ctypes 外部高频调用与顺序隔离测试
tools/thread_stress.cpp                    # pthread 原生压力驱动
tools/verify.py                            # 字段级比对、门槛检查、Markdown/JSON 汇总
tools/collect_env.py                       # 环境与 pthread 支持采集
scripts/setup_env.sh                       # WSL/Ubuntu 构建环境准备与编译
scripts/run_replay.sh                      # 全量可重放验收
tests/test_kernel.cpp                      # 全偏移二分、多尺寸分块、串扰单元测试
```

## 快照协议

每条快照是一行 UTF-8 文本，以 `\n` 结束：

```text
FAC/1|ID=FAC-000001|D=朝阳区·第一辖区|H=08:00-18:00|C=120|S=OPEN|N=阳光社区健身中心
```

字段顺序固定为：

1. `FAC/1`：记录标记/协议版本。
2. `ID=`：设施标识，去重键。
3. `D=`：辖区，包含非 ASCII 文本。
4. `H=`：开放时段。
5. `C=`：容量，无符号整数。
6. `S=`：状态，例如 `OPEN`、`CLOSED`、`MAINTENANCE`、`TEMP_CLOSED`。
7. `N=`：设施名称，包含中文和 `·` 等多字节字符。

内核不要求调用方按字符边界或标签边界切分。`fk_session_feed` 只保留当前尚未遇到 `\n` 的记录尾巴；多字节字符、ASCII 标签、状态值或分隔符被任意切断后，都会在后续字节到达并组成完整行时解析。完整行在当前调用缓冲中零拷贝解析，只有未完成尾段进入会话缓冲。

## 业务语义

- 同一 `ID` 只保留第一次完整解析成功的设施；重发条目计入 `duplicate_records`，不会重复进入候选、辖区名额或状态计数。
- 若同一 ID 的字段内容冲突，内核记录 `conflicting_duplicates`；固定种子生成器中的重发均为逐字节相同副本。
- 候选清单默认过滤 `status == "OPEN"`，按设施 ID 的 UTF-8/字节序确定性排序。
- `district_stats` 对每个辖区输出全部唯一设施数、总容量、OPEN 候选数和 `available_slots`（OPEN 设施容量之和）。
- `status_counts` 输出所有唯一设施的状态分布；`status_filter_result` 输出过滤状态、匹配数和排序后的 ID 列表。
- 所有结果 JSON 使用确定性键序和数组顺序，不含时间戳或随机 ID。

## 切分方案

生成器默认种子为 `20261209`，产出五档规模：

| 档位 | 唯一设施 | 额外重发 | 物理条目 | 典型流大小 |
| --- | ---: | ---: | ---: | ---: |
| `min` | 500 | 100 | 600 | 约 0.05 MB |
| `small` | 2,000 | 400 | 2,400 | 约 0.21 MB |
| `medium` | 20,000 | 4,000 | 24,000 | 约 2.13 MB |
| `bench` | 48,000 | 9,600 | 57,600 | 约 5.15 MB |
| `max` | 64,000 | 12,800 | 76,800 | 约 6.89 MB |

每档生成五类计划：

- `byte`：每个 chunk 恰好 1 字节，覆盖逐字节投喂。
- `regular`：固定 64 KiB 常规块。
- `half_tag`：在 `FAC/1`、`ID=`/`D=`/`H=`/`C=`/`S=`/`N=` 标签和 `|` 分隔符内部设置显式切分点。
- `utf8_mid`：在每个多字节 UTF-8 序列的内部字节边界切分，包含 2/3/4 字节字符。
- `burst`：确定性突发块长，混合 1–15 字节、64–4095 字节和 8–73 KiB 块，并注入保证的 UTF-8 中断点。

计划使用小端二进制格式 `FKPLAN1`，支持 `fixed` 与 `lengths` 两种模式；`generated/splits/<scale>/split-manifest.json` 记录块数和边界审计计数。

## C ABI

外部进程可直接链接 `build/libfacility_kernel.so`，或通过 `ctypes`/FFI 调用：

```c
fk_options options;
fk_options_init(&options);                 /* status_filter = "OPEN" */

fk_session *session = NULL;
fk_session_create(&options, &session);

for (each arbitrary chunk) {
    fk_session_feed(session, chunk.data, chunk.size);
}

fk_result *result = NULL;
fk_session_finish(session, &result);
printf("%s\n", result->json);
fk_result_free(result);
fk_session_destroy(session);
```

高频、无会话的单次调用使用：

```c
fk_result *result = NULL;
fk_process_snapshot(data, length, &options, &result);
/* use result->json */
fk_result_free(result);
```

`fk_process_snapshot` 每次创建私有解析会话，不使用全局解析缓冲或可变结果缓存；两个不同输入按 A/B、B/A 顺序交替调用时，输出与单独调用逐字段一致。Python 驱动中的 `crosstalk` 检查覆盖该性质。

## 性能与内存口径

- `feed_throughput_mbps`：计时区域覆盖该配置的全部 `fk_session_feed` 调用；分帧、UTF-8 重组、解析、去重和增量聚合都在该区域内完成。这是流式切块投喂的主吞吐指标。
- `end_to_end_throughput_mbps`：额外包含会话创建、`fk_session_finish` 排序和完整 JSON 渲染/所有权交接，用于观察报告生成成本。
- 每个配置先执行一次不计入报告的预热，再运行多轮；报告记录每轮、中位数、最小值和最佳值。
- 单次 chunk 调用延迟使用固定 100 ns 桶直方图并跟踪精确最大值；外部十万次 `fk_process_snapshot` 调用保存全部样本并计算精确 p50/p95/p99/max 和十窗口尾趋势。
- 每个 `fk-replay` 配置是独立进程，`getrusage(RUSAGE_SELF).ru_maxrss` 记录该配置的进程峰值 RSS；门槛为最大规模所有配置不超过 256 MiB（262144 KiB），`min.regular` 到 `max.regular` 峰值增长不超过 64 MiB（65536 KiB）。
- 内核不缓存整段输入：流式会话只保留当前未完成行、唯一设施索引和聚合状态；回放驱动读取输入用于分块指针测量，但内核路径没有无界缓冲。

验收脚本 `tools/verify.py` 对所有 5 档 × 5 方案比较内核 JSON 与 Python 独立参考，递归输出首个差异路径，并统计缺失、额外、字段不一致和重复计入设施数。必需的四类切分 `byte`、`half_tag`、`utf8_mid`、`burst` 必须全部零差异；额外 `regular` 也参与同样检查。

## 手动执行

```bash
# 准备 g++/CMake/pthread 并构建
bash scripts/setup_env.sh

# 仅重新生成数据
./build/fk-generate --root generated --seed 20261209

# 生成某档独立参考
python3 tools/reference.py \
  --stream generated/datasets/bench.bin \
  --out generated/references/bench.reference.json

# 单配置回放
./build/fk-replay --scale bench --scheme byte --iterations 5
./build/fk-replay --pair --scale bench --iterations 7

# 外部进程高频与串扰检查
python3 tools/external_calls.py --calls 100000

# POSIX 线程驱动
./build/fk-thread-stress --payload generated/crosstalk/a.bin \
  --calls 50000 --threads 4 --out reports/thread_stress.json

# 汇总并执行门槛判定
python3 tools/verify.py
```

可通过环境变量调整全量重放：

```bash
SEED=20261209 CALLS=100000 ITERATIONS=5 PAIR_ITERATIONS=7 bash scripts/run_replay.sh
```

## 环境说明

当前交付环境为 WSL2 Ubuntu 26.04、g++ 15.2.0、CMake 3.30.5、GNU Make 4.4.1、glibc 2.43 和 Python 3.14。`scripts/collect_env.py` 会实际编译并运行一个 `pthread_create`/`pthread_join` 小程序，确认 POSIX 线程运行库支持。若 PATH 中存在失效的本地 `g++` 包装器，`scripts/setup_env.sh` 会优先使用 `/usr/bin/g++`。
