# DFK 园林场地距离场内核对账

本工作区交付一个本地、确定性、可高频调用的 C++20 平方欧氏距离场内核，以及独立参考生成、批次对账、顺序/分批不变性、性能与内存记录。不依赖网络或外部服务。

## 构建

```bash
./scripts/build.sh
```

脚本优先使用可工作的 `/usr/bin/g++`，也接受 `CXX=/path/to/compiler`。产物：

- `build/dfkctl`：外部进程入口。
- `build/test_kernel`：暴力逐格对照与等距规则单元测试。

手动构建等价命令见 `Makefile`。当前环境的 `/home/liang/.local/bin/g++` 包装器指向已缺失的工具链路径，因此脚本会自动选择 `/usr/bin/g++`。

## 一键验收与记录

```bash
python3 tools/generate_fixtures.py --clean
python3 tools/run_acceptance.py
```

`run_acceptance.py` 会重建并运行单元测试，生成/读取以下可回看记录：

- `artifacts/records/acceptance_summary.json`：12 项业务验收判定与关键指标。
- `artifacts/records/acceptance_report.md`：人读汇总表和证据索引。
- `artifacts/records/verification_*.json`：C++ 内核与 Python/SciPy+KDTree 独立参考的逐格差异。
- `artifacts/records/order_invariance.json`、`order-runs/`：正向、反向、洗牌、两种分块边界共 8 种提交方式。
- `artifacts/records/repeat_batch_check.json`、`repeat-run-1/`、`repeat-run-2/`：重复批次文件哈希。
- `artifacts/records/performance_table.json`、`performance_*.json`、`logs/bench_*.log`：同轮吞吐、P50/P95/P99、峰值 RSS。
- `artifacts/records/memory_scaling.json`、`performance_memory_stream_*.json`：256→2048 流式探针内存倍率。

夹具默认写入 `workloads/generated/`（约 1.2 GiB，已在 `.gitignore` 中忽略），包含 416 份 64–2048 格掩膜、全障碍/无障碍/单障碍/边界环/孤岛/等距对称/1% 稀疏/60% 稠密/极端批次。

## 命令协议

### 批次核对

```bash
./build/dfkctl verify \
  --manifest workloads/generated/correctness.json \
  --report artifacts/records/verification_correctness.json

./build/dfkctl batch \
  --manifest workloads/generated/order_forward.json \
  --output-dir /tmp/dfk-order-forward \
  --full
```

`batch` 为每份掩膜写出：

- `<index>_<id>.json`：掩膜级汇总与流式不足格清单；清单逐条包含 `row/col/x/y`、`distance_squared`、`owner.row/col/x/y`、`category`。
- `<index>_<id>.dfk`（`--full`）：小端 `DFKOUT1` 二进制，依次为 `i32 width/height`、`i32 distance[N]`、`i32 owner_index[N]`。
- `batch_index.json`：机器可读的输出路径、最大值、不足计数、不可达数和字段校验和。
- `batch_summary.jsonl`：逐份摘要。

### 同轮性能基准

```bash
./build/dfkctl bench \
  --manifest workloads/generated/perf_mixed_512.json \
  --rounds 2 --threads 12 \
  --report artifacts/records/performance_main_512.json
```

每次任务计时范围是工作线程内的“读取掩膜 + 求解 + 汇总”。报告同时给出：

- `throughput_masks_per_s` 与 `latency_ms.p95_nearest_rank`，二者来自同一连续运行。
- `memory_kb.vm_hwm`：读取 `/proc/self/status` 的进程峰值常驻内存。
- `strict_400_mps_p95_25ms` 与 `relaxed_260_mps_p95_40ms` 两套互换判据。

### 内存缩放探针

```bash
./build/dfkctl memory-probe \
  --manifest workloads/generated/mem_2048.json \
  --report artifacts/records/performance_memory_stream_2048.json
```

该模式使用按列增量构造的确定性抛物线下包络，不保留 `N` 格距离/归属数组，只保留行障碍索引和单列包络；用于 256→2048 峰值内存倍率证据。其最大值与不足计数已与全量内核交叉核对。

### 单文件调用

```bash
./build/dfkctl solve \
  --mask workloads/generated/correctness/masks/tie_four_corners_121.mask \
  --json-output /tmp/result.json \
  --full-output /tmp/result.dfk \
  --clearance-cells 2
```

## 格式与确定性规则

掩膜二进制 `DFKMASK1`（小端）：

```text
char[8] magic = "DFKMASK1"
u32 version = 1
u32 id_len; char id[id_len]
i32 width, height
u32 category_count = width*height
i32 category[category_count]
u32 obstacle_count
i32 obstacle_row[obstacle_count]
i32 obstacle_col[obstacle_count]
```

参考二进制 `DFKREF1\n` 包含 `i32 distance[N]`、`i32 owner_y[N]`、`i32 owner_x[N]`；无障碍时距离和坐标均为 `-1`，JSON 中 `max_distance_squared=null`、`reachable=false`。

等距归属采用唯一、与提交顺序无关的行主序规则：平方距离最小；并列时选择最小障碍行，同行再选择最小列。内核通过整数 crossover 断点实现该规则；`tests/test_kernel.cpp` 用暴力枚举对照固定形态和 300 组随机小掩膜。

## 代码结构

- `include/dfk/types.hpp`：公共数据结构与魔数。
- `include/dfk/distance_kernel.hpp`、`src/distance_kernel.cpp`：两遍精确 EDT、规范等距、汇总和 JSON/二进制输出。
- `include/dfk/stream_probe.hpp`、`src/stream_probe.cpp`：低内存缩放探针。
- `include/dfk/json.hpp`、`include/dfk/manifest.hpp`、`src/io.cpp`、`src/main.cpp`：JSON 清单、二进制契约和 CLI。
- `tools/dfk_common.py`：夹具格式、SciPy/KDTree 独立参考和规范等距校正。
- `tools/generate_fixtures.py`：确定性批次生成。
- `tools/run_acceptance.py`：验收编排和记录生成。

性能数字受共享主机其他任务影响；正式验收记录以 `artifacts/records/acceptance_summary.json` 中最后一次完整 `run_acceptance.py` 运行为准。
