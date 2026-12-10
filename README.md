# IntervalKernel — 基因组区间压缩选择向量与覆盖度内核

从零实现的 C++17 原生内核，用于把夜间到达的样本变异记录与基因组区间面板
组织成下游关联分析可直接消费的产物：每个区间声明输出确定性样本序列、压缩
位向量、RLE、两档读深覆盖账目、目标标签缺口和可定位的不一致清单。

工程只依赖 C++17 标准库；自带确定性语料、独立 Python oracle、原生参照对账器、
故障注入、单元测试和连续批次性能/内存验收。原题面归档在
[`docs/task-statement.md`](docs/task-statement.md)。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本会使用 `/usr/bin/g++-15` 配置 Release 构建（当前环境 PATH 中的
`g++` shim 指向已不存在的工具链；如本机 `g++` 正常，可用
`CXX=g++ ./scripts/run_acceptance.sh`），然后：

1. 构建 `interval-kernel`、`interval-tests`、`interval-bench`；
2. 运行 84 项 C++ 单元断言；
3. 生成固定种子边界语料与独立 Python 真值；
4. 运行内核并由 C++ 对账器逐项核对序列、掩码、偏移和覆盖度；
5. 注入选择/覆盖不一致，验证逐条定位；
6. 运行 2000 个基准批次和 64 个三倍规模批次的性能、尾延迟与 RSS 门限。

最近一次完整运行结果为 `ACCEPTANCE PASS`，`103/103` 个 Python 验收检查通过，
报告位于 `artifacts/runs/acceptance-report.json`，人读摘要位于
`artifacts/runs/summary.txt`。关键实测：

| 档位 | 配置 | 内核吞吐 | p95 / max | 峰值 RSS | 备注 |
|---|---:|---:|---:|---:|---|
| 基准 | 1000 样本 × 200 位点 × 256 声明，2000 批，2 worker | 223,703 样本/s | 5.146 / 7.929 ms | 19.63 MiB | RSS(2000)/RSS(100)=1.0196 |
| 三倍规模 | 3000 样本 × 600 位点 × 768 声明，20% 零位点，64 批，8 worker | 192,435 样本/s | 22.052 / 23.549 ms | 60.11 MiB | 基准比值 0.860 ≥ 0.70 |

性能数字来自 `interval-bench` 对连续进程内 `process_batch_parallel` 调用的
墙钟计时；吞吐分母只含内核调用，不含基准生成器造数。报告同时保留包含造数的
`throughput_samples_per_second_wall`。

可用环境变量调整验收规模：

```bash
IVK_BENCH_BATCHES=2000 IVK_SCALE_BATCHES=64 \
IVK_BASELINE_THREADS=2 IVK_SCALE_THREADS=8 \
./scripts/run_acceptance.sh

# 只跑功能、oracle、对账和故障注入，不跑长性能基准
IVK_SKIP_BENCH=1 ./scripts/run_acceptance.sh
```

## 语义口径

- 区间一律为左闭右开 `[start, end)`：坐标等于 `start` 的位点计入；坐标等于
  `end` 的位点不计入。同一坐标上的右端点移除事件先于左端点加入事件处理，因此
  相邻区间共享端点时，该端点唯一归属于把它作为左端点的后一个区间。
- 读深门槛采用“达到门槛”的包含语义 `depth >= threshold`。验收语料中两档为
  `8` 和 `24`，并显式放置深度恰好为 8/24 的位点，防止把等号边界写成严格大于。
- 除 `coordinate` 全位点视图外，CLI 默认输出 `depth_ge_8`、`depth_ge_24`
  两个覆盖视图；可通过 `--thresholds` 修改。
- 每个区间的入选样本序列严格按输入样本顺序排列，不按 ID 字典序或处理完成顺序
  重排。并行分块只影响计算，不改变合并后的输入序。
- 压缩选择向量使用 1 bit/样本：样本下标 `i` 对应字节 `i / 8` 的
  `1 << (i % 8)`（字节内 LSB-first）。JSON 中同时给出 `mask_hex`、
  `byte_offset=0`、`bit_offset=0` 和 RLE 游程，便于下游直接消费。
- 重复声明的区间保留为独立 `declaration_index` 行：每行都有自己的序列、掩码和
  覆盖账目，计入次数等于面板声明条数；逻辑归属键为
  `(interval_id, start, end, target_labels)`，同一位点不会因重复声明产生第二个
  逻辑区间归属。
- 目标标签集合按样本 `group_label` 或可选标签匹配。若某视图缺少目标标签，
  `gaps.jsonl` 给出缺失标签、缺口样本数和候选样本；候选均来自本批实际记录，
  并标注是否在区间内、重叠位点数、最大读深、当前视图是否入选和建议动作。

## 输入格式

### 样本记录 `samples.tsv`

```text
# sample_id	group	site_count	positions	depths	labels
S001	case	3	1000,1500,1999	8,32,16	case;cohortA
S015	case	0	-	-	case
```

- 第 4、5 列分别为逗号分隔的升序坐标和整型读深，数量必须等于 `site_count`。
- 零位点样本使用 `0` 与 `-`，不会被丢弃，其掩码全零且仍参与样本编号空间。
- 第 6 列可选，用 `;` 或 `,` 分隔额外标签；缺省时使用分组标签。
- 解析器也兼容无 Tab 的 legacy 空白格式：
  `sample_id group site_count p1 ... pn d1 ... dn`。

### 区间面板 `intervals.tsv`

```text
# interval_id	start	end	target_labels
IV_A	1000	2000	case;control
IV_B	2000	3000	control;male
IV_A	1000	2000	case;control
```

重复的 `IV_A` 行就是重复声明；行号即 `declaration_index`。也支持带显式
声明 UID 的六列形式：`declaration_uid	interval_id	start	end	labels	note`。

### 业务参照（可选但推荐）

区间入选清单 `reference_selection.tsv`：

```text
declaration_index	view	interval_id	selected_ids	mask_hex
0	coordinate	IV_A	S001,S008	...
0	depth_ge_24	IV_A	S001	...
```

覆盖度汇总 `reference_coverage.tsv`：

```text
declaration_index	view	selected_samples	covered_sites	depth_sum	mean_depth
0	coordinate	2	3	56	18.666666666666668
```

`interval-kernel process --selection-reference ... --coverage-reference ...`
会在计算后直接对账，并把全部不一致流式写入 `mismatches.jsonl`；存在差异时
CLI 退出码为 `2`。`--normalize-identifiers` 可在编号排版不同但数字口径相同时
按数字序列归一比较。

## 输出文件

- `interval_results.jsonl`：每个区间声明一行，包含三个视图的样本下标、样本 ID
  序列、packed mask hex、RLE、覆盖账目和缺口报告。
- `coverage.jsonl`：每个区间声明 × 每个视图一行的扁平覆盖账目，便于与汇总参照
  逐行核对。
- `gaps.jsonl`：仅包含未满足目标标签的缺口条目和可定位候选清单。
- `mismatches.jsonl`：接入参照时输出的逐条不一致，字段包含
  `kind/declaration_index/declaration_uid/interval_id/view/sample_id/position/expected/actual`。
- `summary.json`：样本数、声明数、视图、耗时、重复声明数、跨声明行账目合计和
  输出文件路径。
- `masks/decl_XXXX_<view>.mask`：仅在传入 `--write-mask-files` 时写出原始
  打包掩码字节。

## 手动构建与运行

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++-15
cmake --build build --parallel "$(nproc)"
./build/interval-tests

./build/interval-kernel version
./build/interval-kernel process \
  --samples artifacts/fixtures/edge/samples.tsv \
  --intervals artifacts/fixtures/edge/intervals.tsv \
  --output-dir /tmp/ivk-edge-out \
  --thresholds 8,24 \
  --threads 2 \
  --selection-reference artifacts/fixtures/edge/reference_selection.tsv \
  --coverage-reference artifacts/fixtures/edge/reference_coverage.tsv

./build/interval-bench --profile baseline --batches 2000 --threads 2 \
  --out artifacts/runs/bench-baseline.json
./build/interval-bench --profile scale --batches 64 --threads 8 \
  --out artifacts/runs/bench-scale.json
```

## 实现要点

- 一次性收集所有区间端点并排序去重，用事件扫描生成每个端点切片上的活动声明
  集合；位点查询等价于严格执行 `[L,R)`，并天然处理端点顺序。
- 每个样本的位点已升序，因此在同一样本内用单调 `cut` 指针推进端点切片，避免
  每个位点重复二分整个区间表。
- 样本块并行扫描、区间块并行归并；线程数可通过 `--threads` 控制，结果顺序和
  掩码与单线程逐字段一致。
- 覆盖整数使用 `uint64_t` 累加；均值仅作为浮点展示，参照比较使用
  `1e-9` 相对容差，整数计数和深度和要求精确相等。
- 不一致条目以 JSONL 流式落盘，内存中只保留计数；单批状态规模由样本数、区间数
  和输出集合决定，不随连续批次数累积。基准进程在第 100 与第 2000 批读取
  `/proc/self/status` 的 `VmRSS`，并用 `getrusage` 记录峰值。

## 目录

```text
CMakeLists.txt
scripts/run_acceptance.sh
include/ivk/           模型、解析、内核、输出、对账接口
src/                   解析器、坐标索引内核、JSONL 输出、参照对账
tools/cli_main.cpp     interval-kernel 命令行
tools/bench_main.cpp   基准/尾延迟/RSS 驱动
tools/verify_acceptance.py 独立 oracle 与 103 项验收
tests/test_kernel.cpp  84 项无第三方依赖单元测试
docs/                  原题面与补充说明
artifacts/runs/        验收报告和基准 JSON
artifacts/fixtures/edge/ 固定边界语料、参照和运行产物
```

## 业务要求对照

- 要求 1：Python oracle 对 8 个声明 × 3 个视图逐位比较 ID 序列、掩码 hex 和
  偏移；C++ 原生对账器也对同一份 TSV 参照零差异。
- 要求 2：端点/相邻共享端点/重复声明由单元测试与 oracle 不变量覆盖；重复行保留
  独立账目且数值一致。
- 要求 3：两档门槛包含恰好等于 8/24 的深度；计数、位点总和、深度和精确核对，
  均值相对容差 `1e-9`。
- 要求 4：2000 批基准实测超过 12 万样本/s，p95 ≤ 1.6 × max。
- 要求 5：单进程连续 2000 批峰值 RSS 远低于 384 MiB，第 2000/100 批 RSS
  增幅约 2%。
- 要求 6：3000×600×768 且 20% 零位点档的集合/端点检查仍由同一 oracle 覆盖，
  实测吞吐为基准档的 0.860。
- 要求 7：缺口 JSONL 定位到 `declaration_index/interval_id/view` 与候选
  `sample_id`，候选全部来自本批记录。
- 要求 8：故障注入生成的选择和覆盖差异均被定位到区间与样本；mismatch JSONL
  覆盖全部注入条目并可重复输出。
