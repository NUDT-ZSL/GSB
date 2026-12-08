# GSB 再生材料分选帧流查询内核 — 交付说明

本工作区交付一套可集成的原生 C++20 帧流查询内核、固定种子生成器、
可重复基准驱动与独立逐帧参考核对链路。任务书要求的全部性能门限与
一致性验收在本机多档矩阵上实测通过，结果见 `report/BENCHMARK_REPORT.md`
（机器可读：`report/results/gate_evaluation.json`、
`report/results/verification.json`、`report/results/tier_metrics.csv`）。

## 一键复现

```bash
./run_all.sh                # 构建 + 全档位生成 + 边界测试 + 分块扫描 + 基准 + 独立核对 + 报告
./run_all.sh --quick        # 门限档/规模档各 1 次重复（快速冒烟，约 1.5 分钟）
```

脚本使用系统 `/usr/bin/g++`（GCC 15.2，C++20）；镜像 PATH 中
`~/.local/bin/g++` 是指向不存在工具链的失效包装，脚本已显式优先 `/usr/bin`。

## 目录

- `include/gsb/format.hpp` — `GSF1` 帧格式与零依赖编解码（长度前缀、小端、memcpy 安全读）。
- `include/gsb/framer.hpp` / `src/framer.cpp` — 任意切块的流式成帧器，跨块残帧续接、魔数重同步。
- `include/gsb/frame_kernel.hpp` / `src/fast_kernel.cpp` — 优化内核：一次扫描建紧凑索引、
  `(类别,批次)` posting 哈希、类别帧数/重量汇总；块模式零拷贝接管缓冲，流式模式增量索引。
- `include/gsb/baseline_kernel.hpp` / `src/baseline_kernel.cpp` — 随交付的**初始实现**
  （每次查询全量重解析的朴素内核，性能锚点）与 `LegacyProcessFixedChunks` 历史分块缺陷复现器。
- `src/generator.cpp` — 固定种子帧流/批次并发/帧长分布生成器，产出 `frames.bin`、
  `reference.tsv`（整块逐帧参考）、`summary.tsv`、`keys.txt`、`manifest.json`。
- `src/bench.cpp` — 基准驱动：独立进程、逐调用延迟样本(p50/p95/max)、吞吐、VmHWM、查询路径 TSV dump、FNV 校验和 JSON。
- `src/conformance.cpp` — `unit`（5320 项检查：逐字节切分穷尽、精确边界、空/单帧、二进制备注、
  内核语义、旧缺陷复现）与 `dump-chunks`（frames/bytes/boundary/random 调度）、`legacy-dump`。
- `tools/reference_check.py` — 纯 Python 独立解析器与逐列核对（不共用 C++ 解析），含 FNV 校验和双算。
- `tools/run_benchmark.py` — 矩阵编排、门限判定、CSV/JSON/Markdown 报告生成。
- `CMakeLists.txt` / `Makefile` — 两种构建入口；CMake 含 `unit_conformance` CTest。
- `report/` — 报告与结果（`data/`、`results/dumps/` 为可再生成的大体积产物，已 gitignore；
  `reference/` 保留小型逐帧参考样本）。

## 验收对照（默认 3 次重复的最终数值以报告为准）

- 门限档 `base`（10 万帧，均帧长 127B，600fps，8 并发批次，种子 20261209），
  fast/baseline 各 3 次重复、每次 16 轮按键扫描，中位数判定（详见
  `report/BENCHMARK_REPORT.md` 与 `report/results/gate_evaluation.json`）：
- 吞吐 ≥ 初始实现 2.4×：实测加速 **46.3×**（fast 7.54M 记录/s 量级 vs baseline 143.7k）。
- 查询 p95 下降 ≥ 60%：实测 **96.9%**（fast 中位 324.5µs vs baseline 10.52ms）；
  最长单次延迟比 **0.147**（门限 ≤3×）；任意重复的最差单次调用也远低于门限。
- 峰值 RSS 增幅 ≤ 15%：工作负载峰值 RSS fast 21.5 MiB vs baseline 42.2 MiB
  （比值 0.51，不增反降）；帧率 600→1200、并发 8→16 时内存增幅 **+0.2%**（门限 ≤10%）。
- 一致性：19 个档位共 **1,330,401** 帧、**226** 份查询/分块 dump 与独立 Python
  逐帧参考逐列一致，边界错归属 **0**；C++ 单元/边界测试 **5320** 项全部通过；
  旧固定块分块路径在 `conf_matrix` 上复现 **1505** 条缺陷（缺失/字段不一致），
  同一分块输入下新内核为 0。
- 10× 规模 `scale10`（100 万帧，同种子前缀）：吞吐保留 **74.9%**（降幅 25.1%，
  门限 ≤30%）；查询最长中位 9.43ms，为初始实现最长中位 16.09ms 的 **0.59×**
  （门限 ≤5×），且 100 万帧 dump 与参考字节级一致。

## 集成方式

```cpp
#include "gsb/frame_kernel.hpp"
gsb::FastFrameKernel kernel;
kernel.LoadBlock(gsb::ReadFileBytes("frames.bin"));   // 块模式（接管缓冲）
auto rows = kernel.Query("PET", "B0001");            // 逐帧归属（seq 有序）
auto sums = kernel.CategorySummaries();               // 按类别帧数/整数克重量汇总
```

流式终端：`kernel.FeedChunk(ptr, n)` 任意次数后 `kernel.FinishStream()`。
查询接口在索引构建完成后为 const，可多线程并发查询。
