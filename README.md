# 园林景观候选选择内核

面向总平面图拖拽植株、批量布点场景的本地 C++17 候选选择内核。它从苗木与构筑物点位集合中执行半径查询、类别/冠幅/高度过滤，并按确定性全序截断到容量上限；同时附带固定种子生成器、独立逐点全量枚举参考、差异定位器和可重放基准记录。

本项目只使用 C++ 标准库、GNU Make 和 Linux 本地进程/文件能力，不依赖第三方包或外部服务。

## 一键验收

```bash
make test          # 合成全序、生成器确定性、最小验收档 8 万点全量差分
make benchmark     # 构建并运行四档完整验收，生成基准记录
```

`make benchmark` 会依次完成：

1. 固定种子生成四档点位、正确性查询和 50,000 次高频序列；
2. 独立参考程序逐点全量枚举并写出结果；
3. 内核逐查询输出候选；
4. 比对集合、次序、过滤边界和首个偏差；
5. 执行 10 轮近似重合点位稳定性测试；
6. 测量 55 个查询组合、50k 尾延迟、吞吐、分块趋势和峰值 RSS；
7. 生成 `benchmarks/benchmark_record.json` 与 `benchmarks/benchmark_report.md`，任一硬指标失败时脚本返回非零。

当前工作区已生成的一次 PASS 记录见 `benchmarks/benchmark_report.md` 和 `benchmarks/benchmark_record.json`。

## 环境与构建

验证环境为 WSL Ubuntu 26.04、GNU Make 4.4.1、`/usr/bin/g++` 15.2.0（C++17）。若系统尚未安装工具链：

```bash
sudo apt-get update
sudo apt-get install -y g++ make
```

仓库中的 Makefile 会先测试 `CXX` 是否能编译；若用户级 `g++` 包装器指向不存在的 sysroot，会自动回退到 `/usr/bin/g++`。也可以显式指定：

```bash
make CXX=/usr/bin/g++ all
```

主要产物：

- `bin/liblandscape_kernel.a`：可直接链接的静态内核；
- `bin/landscape-generate`：固定种子数据/查询生成器；
- `bin/landscape-reference`：独立逐点全量枚举参考；
- `bin/landscape-query`：内核 TSV 查询程序；
- `bin/landscape-verify`：结果比对与十轮稳定性验证；
- `bin/landscape-bench`：组合/尾延迟/内存基准；
- `bin/landscape-report`：聚合 JSON/Markdown 记录和阈值判定；
- `bin/test_kernel`：无第三方框架的差分测试；
- `bin/example-basic`：最小 API 示例。

## 内核契约

点位记录包含标识、类别、平面坐标、冠幅和高度。生成器 TSV 使用整数单位以保证边界可复现：

- `x_m`、`y_m`、`radius_m`：米，整数；
- `crown_dm`、`height_dm`、过滤上下界：分米，整数；
- 过滤边界为空表示不限；过滤均为闭区间；
- 半径判定为 `dx*dx + dy*dy <= radius*radius`。

候选顺序是唯一全序：

1. 欧氏距离平方升序；
2. 点位标识字符串字典序升序；
3. 输入记录序号升序。

因此重复坐标、重复标识和近似重合点位不会因 `std::sort` 等价元素顺序或重跑而跳动。容量截断始终发生在上述完整顺序之后。

## 直接调用 API

```cpp
#include "landscape/candidate_kernel.hpp"

int main() {
  using namespace landscape;

  std::vector<Point> points = {
      {"P-0000001", "tree", 100.0, 200.0, 80.0, 120.0},
      {"P-0000002", "shrub", 101.0, 200.0, 20.0, 30.0},
  };

  CandidateKernel kernel(std::move(points));

  Query query;
  query.x_m = 100.0;
  query.y_m = 200.0;
  query.radius_m = 20.0;
  query.limit = 20;
  query.category_id = kernel.category_id("tree");  // -1 表示不限类别
  query.min_crown_dm = 0.0;
  query.max_crown_dm = 200.0;

  QueryResult result = kernel.query(query);
  for (const Hit& hit : result.hits) {
    const std::string& id = kernel.point_id(hit.point_index);
    // hit.point_index 对应构造时的点位下标；hit.distance_squared_m2 为距离平方。
  }
}
```

编译示例：

```bash
/usr/bin/g++ -std=c++17 -O3 -Iinclude your_app.cpp \
  bin/liblandscape_kernel.a -o your_app
```

高频批处理可复用 `QueryResult` 容量，调用 `kernel.query_into(query, result)`，避免每次返回和分配结果向量。一次性设计端调用可使用 `kernel.query(query)` 或 `kernel.query_ids(query)`。

## 算法与内存

- 紧凑存储坐标、属性、类别 ID、标识字典序 rank 和输入序号；
- 密度自适应均匀网格使用 CSR 式连续单元格索引，避免大量 `vector<vector>` 分配；
- 查询时按单元格矩形最小距离进入最小堆，优先处理最近单元格；
- 每个通过半径和过滤的候选进入容量上限为 `limit` 的最大堆，堆顶始终是当前最差候选；
- 当已有 `limit` 个候选且下一单元格最小距离大于当前第 `limit` 名距离时剪枝；距离相等的边界单元格仍会处理，以保证 ID/序号 tie-break 正确；
- 最终对容量内候选按统一全序排序；
- 不使用无界查询缓存，不复制整个点位集合；`QueryResult` 和单元格堆只复用调用方容量。

最大档 120,000 点的进程峰值 RSS 实测约 56 MiB，远低于 256 MiB；相对 80,000 点最小档增长约 8 MiB，低于 128 MiB。

## 固定种子数据与重复分布

验收四档为：

| 档位 | 点位数 | 正确性查询数 | 50k 尾延迟序列 |
|---|---:|---:|---:|
| `small` | 80,000 | 1,454 | 50,000 |
| `medium` | 90,000 | 1,454 | 50,000 |
| `large` | 100,000 | 1,454 | 50,000 |
| `xlarge` | 120,000 | 1,454 | 50,000 |

生成器覆盖 6 类标识/类别、乔木/灌木/地被/构筑物/景石/水景属性、空间簇、均匀背景、精确重复坐标、重复标识记录和 1–3 米近似重合簇。每个清单写入 `provenance` 计数和 FNV-1a 字段校验和。

重复查询序列包括：

- `repeat60`：1,000 次调用、400 个唯一参数模板，恰好 600 次重复，重复率 60%，并输出每个模板的调用次数直方图；
- `latency`：50,000 次调用、20,000 个唯一参数模板，重复调用 30,000 次，重复率 60%；
- `stability`：围绕近似重合锚点的 384 个小半径/容量查询，验证器连续重跑 10 轮并逐记录序号比较。

相同 `ScaleSpec` 两次生成的点位、正确性查询、延迟序列和 manifest 逐字段一致；`tests/test_kernel.cpp` 与 CLI 复现均可验证。

## 独立参考与差异定位

`landscape-reference` 是独立翻译单元，不调用网格或内核排序路径：每条查询扫描全部点位，独立执行过滤、整数距离判定和同一全序排序，然后写出截断结果。

`landscape-verify compare` 按查询文件顺序逐查询比较 `point_index` 序列，并输出：

- `queries_checked`、`missing_entries`、`extra_entries`、`order_differences`；
- 首个偏差的 1-based 查询序号、`query_id`；
- 偏差类别 `missing`、`extra` 或 `order`；
- 首个偏差的缺失/多选/期望/实际记录下标。

最终四档、全部过滤组合、空过滤、全部排除边界、60% 重复序列和十轮稳定性的结果均为：缺失 0、多选 0、次序差异 0、稳定性不匹配 0。

## 基准记录

最近一次完整 PASS 快照（`make benchmark` 标准命令，硬件为 Intel Core i7-14650HX）：

| 档位 | p95 | 最长单次 | 50k 吞吐 | 尾趋势 ρ | 峰值 RSS |
|---|---:|---:|---:|---:|---:|
| 80k | 0.0091 ms | 0.173 ms | 523,181 qps | 0.476 | 48.41 MiB |
| 90k | 0.0096 ms | 0.110 ms | 488,470 qps | -0.445 | 50.48 MiB |
| 100k | 0.0098 ms | 0.244 ms | 415,892 qps | 0.313 | 52.31 MiB |
| 120k | 0.0093 ms | 0.188 ms | 457,527 qps | 0.202 | 56.28 MiB |

阈值为 p95 ≤ 1 ms、最长 ≤ 15 ms、最大档吞吐 ≥ 2,000 qps、最大/最小吞吐保留 ≥ 60%、最大档 RSS ≤ 256 MiB、RSS 增长 ≤ 128 MiB。本次最大/最小吞吐比为 87.45%，RSS 增长为 7.87 MiB；四个档位后半段与前半段块 p95 中位数比值均在 1.04–1.14 之间。

性能测量包含 200 次预热；50k 序列逐次记录纳秒延迟，按最近秩计算 p50/p95/p99/max，并切成 100 个 500 调用块计算块 p95 的 Spearman 趋势和线性斜率。逐次明细见 `benchmarks/latency-detail-xlarge-50k.tsv`，分块尾延迟见 `benchmarks/tail-blocks-xlarge.tsv`。

证据文件：

- `benchmarks/benchmark_record.json`：机器可读总记录和全部检查项；
- `benchmarks/benchmark_report.md`：可回看 Markdown 报告和 55 个组合明细；
- `benchmarks/raw/bench-<scale>.summary.tsv`：每档每组合吞吐/分位数；
- `benchmarks/raw/diff-<scale>.json`：逐档差异摘要与首个偏差；
- `benchmarks/raw/stability-<scale>.json`：十轮稳定性报告；
- `benchmarks/raw/manifest-<scale>.json`：种子、计数、校验和和重复分布；
- `benchmarks/raw/acceptance-clean-run.log`：最近一次 `make clean && make benchmark` 的完整输出；
- `docs/task-specification.md`：原始任务题面存档。

## 手动分步复现

```bash
BUILD=build/manual
mkdir -p "$BUILD"

./bin/landscape-generate --scale xlarge \
  --points "$BUILD/points.tsv" \
  --queries "$BUILD/queries.tsv" \
  --latency-queries "$BUILD/latency.tsv" \
  --manifest "$BUILD/manifest.json"

./bin/landscape-reference --points "$BUILD/points.tsv" \
  --queries "$BUILD/queries.tsv" --output "$BUILD/reference.tsv"

./bin/landscape-query --points "$BUILD/points.tsv" \
  --queries "$BUILD/queries.tsv" --output "$BUILD/kernel.tsv"

./bin/landscape-verify compare --queries "$BUILD/queries.tsv" \
  --reference "$BUILD/reference.tsv" --candidate "$BUILD/kernel.tsv" \
  --report "$BUILD/diff.json"

./bin/landscape-verify stability --points "$BUILD/points.tsv" \
  --queries "$BUILD/queries.tsv" --rounds 10 --report "$BUILD/stability.json"
```

清理构建产物可用 `make clean`；`benchmarks/` 下的记录不会被清理。
