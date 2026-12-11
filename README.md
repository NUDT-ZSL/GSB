# GSB 控制网稀疏平差内核

面向控制网进网平差前的本地 C++20 内核。它把控制点与观测连边规范成确定性 CSR
关系，按波段执行法方程稀疏乘、求逐点一次改正量，并给出可复核的行段偏移、逐行非零
区间、点裁决与复测清单。

核心口径见 [docs/model.md](docs/model.md)，命令与输入输出见
[docs/usage.md](docs/usage.md)。

## 关键性质

- **确定性**：点按点号、边按 `(波段, 端点对)` 重排；重复边按稳定键选唯一计入项。
  换批大小、先点/先边、乱序提交后，全部业务文件逐字节一致。
- **不静默丢点**：孤立点、仅自环点、全作废连边点保留零改正量并明确标为不可采信；
  改正量越界点保留数值但剔除。点裁决、采信清单和剔除清单逐点守恒。
- **不截断稀疏关系**：作废边完全不计入，非作废重复边只计一次，自环单独处置；
  长链只标末端复测，不截断链路。稠密行与全部非零元完整进入 CSR。
- **法方程可核查**：`N_ii`、`rhs_i` 与每个对角/非对角项均有独立账目；
  `rhs - N*x` 是按行稀疏乘得到的改正量分子。
- **有界资源**：原始边记录在建图后释放；连续调用复用结果缓冲区。大图按行独立均衡
  分片到最多 4 个线程，小图保持单线程，不改变任何行内累加顺序。

## 构建与测试

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
```

主程序为 `build/gsb_net`，另有同行为 `build/gsb_sparse` 与
`build/controlnet_sparse`。GTest 可由 CMake 自动发现；未发现时仍保留独立断言测试。

## 快速运行

```bash
./build/gsb_net generate --out artifacts/acceptance/base --profile base
./build/gsb_net analyze --corpus artifacts/acceptance/base \
  --out artifacts/acceptance/base-run \
  --batch-size 4096 --correction-limit 1000000
```

常用输出：

| 文件 | 内容 |
| --- | --- |
| `point_bands.tsv` | 逐点逐波段改正量、分子、法方程对角与右端项 |
| `normal_diag.tsv` / `normal_rhs.tsv` | 法方程逐点累加账目 |
| `normal_entries.tsv` | 每个对角/非对角非零项 |
| `csr_entries.tsv` | CSR 物理顺序非零项与全局序号 |
| `row_offsets.tsv` | 行重排后的行段偏移及逐波段密度 |
| `row_nonzero_intervals.tsv` | 每行每波段非零元区间与包含性标志 |
| `point_verdicts.tsv` | 每点采信/剔除及唯一原因 |
| `accepted_points.tsv` / `rejected_points.tsv` | 可进入平差点位与需处理点 |
| `retest_edges.tsv` | 重复、作废、自环、长链末端等复测连边 |
| `report.json` | 规模、计数、CSR 非零数与计算耗时摘要 |

## 一键验收

```bash
bash scripts/run_acceptance.sh
```

脚本会构建、运行 CTest、生成基准/三倍/混合三档语料、执行不同批大小与乱序/先边后点
重放、使用独立 Python 字典实现重算法方程、逐项比较全部改正量与法方程项、校验行账目
和清单守恒，并核对全图与固定非零预算两种调用负载的吞吐、尾耗时和峰值常驻内存。
最终 JSON 报告为 `artifacts/acceptance/acceptance-report.json`。

## 最近一次本机验收

环境：Linux / GCC 15.2 / Release / 单进程。

| 指标 | 基准档 | 三倍档 | 混合档 |
| --- | ---: | ---: | ---: |
| 控制点 | 50,000 | 150,000 | 60,000 |
| 连边记录 | 501,252 | 1,503,558 | 601,482 |
| 波段 | 3 | 9 | 3 |
| CSR 非零元 | 1,120,254 | 3,971,381 | 1,350,231 |
| 全图吞吐（非零元/秒） | 441,024,783 | 496,960,593 | 398,496,000 |
| 全图 p95 / max | 3.25 / 4.24 ms | 10.30 / 12.29 ms | 4.00 / 6.44 ms |
| 峰值 RSS | 93,264 KiB | 331,116 KiB | — |
| 独立口径越界点 | 0 | 0 | 0 |
| 法方程最大相对偏差 | 0 | 0 | 0 |
| 跨批序差异文件 | 0 | 0 | 0 |

固定 200 万非零元预算的连续调用中，三倍档相对基准档吞吐没有下降，p95 增幅约
`57.8%`，最长调用约 `7.23 ms`。基准与三倍档峰值 RSS 分别约为 `91 MiB` 与
`323 MiB`，均低于 `260 MiB` 与 `440 MiB` 上限。

## 输入兼容

- 默认 UTF-8 制表分隔，也接受逗号、分号、竖线与无表头空白分隔。
- 表头别名覆盖点号/id、近似坐标/x、点类型/type、有效标志/valid，以及
  起点/from、终点/to、波段/band、观测值/observation、边权/weight、作废/void。
- 数值按 64 位整数读取，边权使用 double；不会为了性能丢弃小权边。
- 未给表头时，点文件按“点号、坐标、类型、有效标志”，边文件按
  “起点、终点、波段、观测值、边权、作废标记”解释。

## 测试与验收证据

- `tests/selftest.cpp`：去重、自环、全作废、孤立点、长链末端、行区间、跨序逐位一致。
- `tests/gtest_network.cpp`：GoogleTest 版本的核心断言。
- `tools/reference_oracle.py`：不共享 C++ 建图代码的独立字典实现。
- `tools/compare_outputs.py`：流式比较改正量与法方程项。
- `tools/verify_acceptance.py`：校验资源、尾耗时、吞吐、行账目与清单守恒。
- `artifacts/acceptance/acceptance-report.json`：最近一轮 32 项验收检查全部通过。
