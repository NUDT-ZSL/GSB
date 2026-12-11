# Embroidery Review Kernel（ESR1）

面向刺绣制版班次的定宽针迹记录流复核内核。它把刺绣机导出的 40 字节小端记录流按
`工位 × 颜色区段` 汇总为针迹数、平均针距、越界针迹数和颜色连续段数，去重重复工位
上报，保留零针迹工位，并输出可直接下达的送机/退回结论与工位×颜色退回范围。

题面未给出字节偏移；本仓库定义并文档化了自洽的 ESR1 v1 契约，同时提供固定种子语料
生成器、独立 Python oracle、GoogleTest 单元测试和端到端性能/内存验收。协议细节见
[`docs/PROTOCOL.md`](docs/PROTOCOL.md)，原始题面存档于
[`docs/task-statement.md`](docs/task-statement.md)。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本依次执行：

1. 使用 `/usr/bin/g++` 和 Release 配置构建 C++17 内核与 GoogleTest；
2. 运行 `ctest`（6 个核心用例）；
3. 生成边缘语料、444,706 行基准语料和 1,778,824 行四倍语料；
4. 用独立 Python oracle 直接解码二进制并复算参考统计；
5. 比对全部单元零差异、针距相对误差分位、顺序/分块不变性、裁定/退回范围；
6. 每档执行 1 次预热 + 3 次计时，检查时间/内存组合和四倍扩展增幅。

成功时最后输出 `ACCEPTANCE_OK`，完整报告写入
`artifacts/acceptance/acceptance-report.json`，摘要写入
`artifacts/acceptance/summary.txt`。

也可以分开运行：

```bash
./build.sh
ctest --test-dir build --output-on-failure
python3 tools/generate_corpus.py --root artifacts/corpus
python3 tools/oracle.py --dataset artifacts/corpus/base \
  --out artifacts/acceptance/reference/base.reference.json
python3 tools/verify_acceptance.py --perf-rounds 3
```

## 命令行

```bash
./build/embroidery_review analyze \
  --records artifacts/corpus/base/records.bin \
  --stations artifacts/corpus/base/stations.txt \
  --colors artifacts/corpus/base/colors.txt \
  --boundary artifacts/corpus/base/boundary.properties \
  --scales artifacts/corpus/base/scales.properties \
  --batch-id base \
  --out artifacts/run/base-report.json \
  --cells-csv artifacts/run/base-cells.csv
```

- `--records` 可重复传入，也支持逗号分隔多个文件；多个文件作为同一批记录合并归约。
- `--input-dir DIR` 会按文件名排序加入目录下所有 `*.bin`。
- `--out` 省略时 JSON 写到标准输出；指定 `--out` 时原子写报告。
- `--cells-csv` 输出每个合法工位×颜色单元的可回查台账。
- 程序对良构输入返回 0；输入截断、编号清单缺失或出现未登记编号时返回 2 并给出错误码。

生成自定义语料：

```bash
python3 tools/generate_corpus.py \
  --root /tmp/embroidery-corpus \
  --seed 20261211 \
  --base-per-station 140000 \
  --large-multiplier 4
```

## 业务口径

- **完整单元集合**：合法工位清单 × 合法颜色清单；零针迹工位和空颜色单元全部保留。
- **去重身份**：`(station_id, stitch_index)`；重复上报只计一次，重复行数单独统计。
- **颜色连续段**：去重后按工位内 `stitch_index` 排序，扫描全局针序中的颜色游程；
  同一颜色 ID 的多个游程分别计数。
- **平均针距**：仅累加同一颜色连续游程内部相邻针迹的 `hypot(dx,dy) × scale`，
  使用 `__int128` 平方中间量、`long double` 和 Kahan 补偿；空单元/单点头游程按协议
  输出 `null` 与明确状态。
- **越界判定**：直接在定点 raw tick 整数域做闭区间比较，不经过标度浮点转换，避免
  `int32` 极值和边界点误判。
- **送机裁定**：任一单元 `out_of_bounds_count > 0` 即 `RETURN_REQUIRED`，原因码
  `OUT_OF_BOUNDS`；`return_scope` 只包含越界的工位×颜色单元，并带可下达统计。
- **顺序无关**：排序归约使洗牌、分片、分片顺序和重复提交不改变单元值、结论和退回范围。

## 本机验收结果

以下为当前环境执行 `./scripts/run_acceptance.sh` 的实测摘要（机器同时运行其他并行
任务，内核仍远低于限制）：

| 语料 | 输入行 | 唯一针迹 | 合法单元 | 越界针迹 | 颜色段数 | 最大相对针距误差 |
|---|---:|---:|---:|---:|---:|---:|
| `edge-single` | 1 | 1 | 1 | 0 | 1 | 0 |
| `edge-mixed` | 86 | 43 | 9 | 1 | 20 | 0 |
| `edge-boundary` | 4 | 4 | 1 | 3 | 4 | `2.18e-16` |
| `base` | 444,706 | 420,000 | 24 | 41 | 25,808 | `2.05e-16` |
| `large` | 1,778,824 | 1,680,000 | 24 | 41 | 115,915 | `2.05e-16` |

性能与内存（3 次实测中位数/峰值）：

| 规模 | 中位整批墙钟 | 最差墙钟 | 进程峰值 RSS | 允许组合 |
|---|---:|---:|---:|---|
| base（约 44.5 万行） | 0.056 s | 0.057 s | 20.0 MiB | `≤3.0 s 且 ≤256 MiB` |
| large（约 177.9 万行，4.00×） | 0.247 s | 0.255 s | 58.4 MiB | `≤3.0 s 且 ≤256 MiB` |

四倍扩展：中位耗时比 `4.392`，验收上限 `1 + 1.3 × (4 - 1) = 4.9`；峰值 RSS 增长
`38.4 MiB`，低于 `192 MiB`。端到端检查 `66/66 PASS`，GoogleTest `6/6 PASS`。

## 代码布局

```text
include/embroidery/model.hpp    记录、配置、单元、报告数据模型
include/embroidery/util.hpp     小端解码、文件、时间、RSS、JSON 转义
src/config.cpp                 编号清单、边界、标度定义加载
src/analyzer.cpp               读取、排序去重、段扫描、针距与越界归约、裁定
src/report.cpp                 JSON 报告与 CSV 台账
tools/cli_main.cpp             命令行入口
tests/test_core.cpp            GoogleTest 边界/去重/段/零单元/裁定/分区/极值
tools/generate_corpus.py       固定种子确定性语料生成器
tools/oracle.py                独立字节级 Python 参考实现
tools/verify_acceptance.py     零差异、精度分位、不变性、性能与内存验收
scripts/run_acceptance.sh      一键构建与验收
docs/PROTOCOL.md               完整二进制与业务口径契约
```

## 依赖

- C++17 编译器（实测 `/usr/bin/g++` 15.2.0）与 CMake 3.30；
- GoogleTest（工程会自动使用 `/home/liang/.local/gtest-1.17` 或系统库）；
- Python 3 标准库，仅用于语料生成和独立验收，不依赖第三方包。
