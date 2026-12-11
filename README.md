半导体量测工艺工程师在签发当期晶圆分区统计之前，要拿整批量测站位记录逐点判归各扇区，再按扇区汇总点数与占比，核对这一期的分区口径是否仍然落在工艺窗口内。分区定义写明了中心坐标、起始角、各扇区的角度边界，以及相邻扇区之间预留的重叠带宽度；站位记录给出每个点相对中心的极坐标方向与半径，单批点位从数十万到数千万不等。工艺组手里另有一份不依赖记录流的逐点归属参考结论，用来判断当期统计能不能签认。近几期复核中，工程师把同一批点改成另一种批次切分与提交次序后，落在扇区边界和重叠带里的点归属开始来回翻转，个别的点被同时计进了相邻两个扇区；批规模一放大整批复核就跑不完，长时间连着提交时还冒出秒级停顿，常驻内存也随运行时长往上走，当期分区统计迟迟签不下来。

运行条件：
运行环境为 Linux（WSL Ubuntu），g++ 与 CMake 可用，GoogleTest 与 POSIX 线程库在系统中可用。
输入为工作区自带的固定资料：扇区分割定义文件（中心坐标、起始角、各扇区角度边界、重叠带宽度），成批查询点文件（相对中心的方向角与半径）及独立参考的逐点归属结论；不同批次切分与提交次序由业务方给定。
性能与内存观测在单机上按业务进程连续提交的批次统计，点位规模覆盖基准规模与 4 倍规模。

业务要求：
1. 对基准点位规模的全部查询点给出唯一的扇区归属编号，并与独立参考的逐点归属结论逐点相同、差异点数为零；落在扇区角度边界上的点与落在重叠带内的点同样只得到唯一扇区，且结果中区分该点是边界命中还是重叠带命中。
2. 按扇区给出的点数与占比须与该次逐点明细累加逐项相等、差异为零；同时归入两个扇区的点数为零，任何扇区都未归属的点数也为零；全部扇区点数之和等于输入有效点数，重叠带宽度取零时这一等式同样成立。
3. 在同一机器、同一输入顺序下连续提交 500 个复核批次时，整批吞吐不低于每秒 2 千万点且单批调用 95 分位耗时不高于 60 ms；或按高吞吐取向吞吐不低于每秒 5 千万点且 95 分位耗时不高于 120 ms。吞吐与 95 分位耗时须同时落在其中一种组合内，不得出现吞吐落在 2 千万与 5 千万每秒之间而耗时又超过 60 ms 的状态。
4. 同一轮运行的业务进程峰值常驻内存不超过 256 MiB，点位规模扩至基准的 4 倍时峰值内存不超过基准规模的 2.5 倍；这两种取向之下都不得以放宽逐点归属零差异或扇区汇总自洽来换取内存空间。
5. 在不同批次切分与乱序提交下，逐点扇区归属、裁决标记与扇区汇总须逐字段一致、一致率为 100%；任一扇区的点数与占比不因切分口径或提交次序改变而改变。
6. 空点批、仅含一个点、全部点方向相同、全部点落在同一扇区边界上、重叠带宽度为零、扇区数不少于 4096 六类输入均须返回完整结果，不崩溃也不挂起；空点批的各扇区点数全为零，单点输入的汇总与其逐点明细互相一致。
7. 工艺工程师对某一扇区计数有疑问时，可按点位编号取到该点所属扇区、方向角取值以及它被判为边界命中还是重叠带命中，取到的内容与该次逐点明细一致，无需整批复核即可对单点结论做出重判或保留决定。
8. 复核结果须同时携带本次扇区分割定义与该次批次切分的可读标签，使同一批点在换过切分或换过分区定义后得到的归属差异能就地分辨属于哪一侧变化；标签取值必须与所用定义和切分一致，不得出现归属由 A 定义产生而标签写成 B 定义的情况。

验收：
逐点归属与参考零差异且扇区汇总自洽；连续批次复核在两种允许取向之一内达到吞吐与 95 分位耗时，峰值内存同时达标。

## 实现交付

本仓库交付 C++17 高性能分区复核工程 `sectorledger`，包含核心库、CLI、独立断言测试、GoogleTest 用例和 Python 独立验收器。固定语料与参考结论位于 `artifacts/acceptance/`，本次重建的端到端证据位于 `artifacts/final/`。

### 一键验收

```bash
bash scripts/run_acceptance.sh
```

脚本会配置并构建 Release 二进制、运行 CTest、复核 800,150 点主语料、六类边缘输入、两套乱序切分重放、单点查询、500×200,000 点性能基准和 1×/4× 二进制内存流，最后运行 `tools/verify_acceptance.py`。完整报告写入 `artifacts/final/acceptance-report.json`；最近一次运行共 8,429 项检查、0 失败。

也可以手动构建和测试：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++ \
  -DCMAKE_PREFIX_PATH=/home/liang/.local/gtest-1.17
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

### 裁决口径

- 将方向角相对 `start_angle_deg` 映射到闭环 `[0,360)`，按定义中的 `boundaries_deg` 建立有序半开区间，`upper_bound` 确定唯一扇区；精确边界归 `boundary_owner=start_sector` 对应的起始扇区。
- `band_placement=centered` 时，以每个环形边界为中心、`overlap_width_deg/2` 为半径识别重叠带；点仍按规范半开区间得到唯一扇区，标记为 `overlap`。
- 精确边界优先于重叠标记；`overlap_width_deg=0` 时不产生重叠命中。
- 跨 `360°` 的末条边界与首边界是同一闭环边界；例如 `start=17.5` 时 `377.5°` 精确命中第 1 扇区，其两侧重叠分别规范归入第 24 和第 1 扇区。
- 归属只依赖定义和点自身坐标，不依赖批次切分、文件顺序、提交次序或线程调度；并行块只做无共享计数后归约。

### 常用命令

```bash
# 整批复核并与独立参考逐点比较
./build/sectorledger review \
  --definition artifacts/acceptance/corpus/base/definition.json \
  --points artifacts/acceptance/corpus/base/points.jsonl \
  --reference artifacts/acceptance/corpus/base/reference.jsonl \
  --out artifacts/final/base-run --threads 8 \
  --batch-label base-full-800k --split-label whole-file-v1 \
  --submission-order input-seed-20261211

# 按业务方清单乱序重放
./build/sectorledger replay \
  --definition artifacts/acceptance/corpus/base/definition.json \
  --manifest artifacts/acceptance/corpus/base/split_contiguous_shuffled.json \
  --out artifacts/final/replay-contiguous_shuffled --threads 8

# 500 个连续批次性能基准
./build/sectorledger bench \
  --definition artifacts/acceptance/corpus/base/definition.json \
  --batches 500 --warmup-batches 20 --points-per-batch 200000 \
  --threads 8 --profile standard --out artifacts/final/bench-standard.json

# 有界内存流式读取 SCTPTS01 二进制点流
./build/sectorledger stream-memory \
  --definition artifacts/acceptance/corpus/base/definition.json \
  --input artifacts/acceptance/memory/scale4.spt \
  --chunk-size 65536 --threads 1 --out artifacts/final/memory-scale4.json

# 按点位编号单点回查，无需整批复核
./build/sectorledger query \
  --definition artifacts/acceptance/corpus/base/definition.json \
  --points artifacts/acceptance/corpus/base/points.jsonl \
  --point-id P0000000001
```

`review` 产出 `details.jsonl` 与 `sector_summary.json`；明细包含 `point_id`、方向角、半径、唯一 `sector`/`sector_label`、`verdict`、命中边界角、距离、定义 ID/标签/指纹以及批次切分标签。汇总中的点数、占比、边界/重叠计数均由同一批明细累加得到。

### 最近实测结果（本机当前负载）

- 主基准 800,150 点：与独立参考的扇区和裁决差异均为 0；边界命中 50、重叠命中 18,719。
- 两套切分/乱序重放：800,150 点逐点核心字段与整文件结果一致率 100%，24 个扇区计数向量完全相同。
- 500×200,000 点基准：p95 约 2.30 ms（要求 ≤60 ms），内核吞吐约 99.5M 点/秒（要求 ≥20M），`passes_selected_combo=true`。
- 内存流：1× 为 1,000,000 点、4× 为 4,000,000 点；峰值 RSS 分别约 7.2 MiB 和 7.2 MiB，比值约 0.997，远低于 256 MiB 与 2.5× 限制。
- 空批、单点、全部同向、全部同一边界、重叠宽度为零、4,096 扇区六类输入均返回完整结果并通过参考比对。

### 目录

- `include/sectorledger/`：JSON、领域模型、定义裁决、线程池、报告接口。
- `src/core.cpp`：定义解析、闭环裁决、并行引擎、二进制流与资源测量。
- `src/jsonl.cpp`：高性能 JSONL 点记录解析。
- `src/output.cpp`：明细、汇总、重放、性能和内存 JSON 序列化。
- `src/cli.cpp`：`review`、`replay`、`bench`、`stream-memory`、`query` 命令。
- `tests/test_core.cpp`：零依赖断言测试；`tests/test_gtest.cpp`：GoogleTest 用例。
- `tools/verify_acceptance.py`：独立验收器；`scripts/run_acceptance.sh`：一键验收入口。
