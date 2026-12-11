# NightArchive — 夜空目标巡查定宽归档回写内核

面向夜间巡查平台月度复查的 C++20 定宽十进制归档工具。它按使用方提供的格式
说明逐字段解析、校验、回写，并同步计算视场覆盖与目标亮度分级；整批处理采用
流式读取、固定大小缓冲和外存分片聚合，不把整晚归档读入内存。

当前工作区已完成一键验收：`47/47` 项检查通过。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本会完成：

1. Release 构建与 C++ 单元测试；
2. 用固定种子生成 12 万行常规批次、4 万行极端批次、64 行边界批次，以及
   4 万/16 万行内存扩展批次；
3. 运行独立 Python oracle，逐行逐字段比较回写文本、列宽、摘要与版本指纹；
4. 用 7/4093/1048576 字节三种分块方式检查归档字节完全一致；
5. 注入 37 个字段差异，检查差异清单完整、可回指归档，且分块后逐字节一致；
6. 对照逐字段参考路径，检查吞吐 ≥ 12 倍、p95 与批次最长调用 ≤ 1/5；
7. 检查极端批次 p95 相对常规批次增幅、4 倍行数 RSS 增幅和 192 MiB 上限。

报告写入 `artifacts/runs/acceptance-report.json`，人读摘要写入
`artifacts/runs/acceptance-summary.txt`。

## 快速使用

```bash
cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"

./build/nightarchive validate-spec --spec config/nightwatch.fwspec

./build/nightarchive process \
  --spec config/nightwatch.fwspec \
  --input artifacts/corpus/regular.txt \
  --output artifacts/runs/regular.archive \
  --summary-out artifacts/runs/regular.summary.json \
  --chunk-size 65536

./build/nightarchive reconcile \
  --spec config/nightwatch.fwspec \
  --expected artifacts/runs/expected.archive \
  --actual artifacts/runs/regular.archive \
  --diff-out artifacts/runs/field-differences.jsonl \
  --summary-out artifacts/runs/field-differences.summary.json
```

`reconcile` 完全一致返回 `0`，发现字段差异返回 `3`，输入或格式说明错误返回 `2`。

## 默认归档格式

格式说明在 [`config/nightwatch.fwspec`](config/nightwatch.fwspec)。默认总行宽
72 列，字段连续、右对齐、空格补位：

| 字段 | 列范围 | 宽度 | 类型 | 回写口径 |
|---|---:|---:|---|---|
| `view_id` | 1–8 | 8 | uint64 | 保留源十进制拼写 |
| `observed_at` | 9–26 | 18 | uint64 | 保留源十进制拼写 |
| `target_brightness` | 27–44 | 18 | decimal | 保留负零、指数与精度 |
| `sky_background` | 45–62 | 18 | decimal | 保留负零、指数与精度 |
| `detection_count` | 63–72 | 10 | uint64 | 保留源十进制拼写 |

十进制语法覆盖定点和指数形式，例如 `001.2300e+02`、`.5`、`5.`、
`-0.000000000e+00`、`-1.234567890e+300`。`preserve` 模式逐字节保留符号、
负零、指数记号、小数位和末位精度，是默认回写口径；格式说明也支持 `plain`、
`scientific`、`auto` 规范写法，并保证不截断、不越界。

完整字段语法、回写规则、版本标注、差异格式和性能口径见
[`docs/protocol.md`](docs/protocol.md)。原始业务要求保留在
[`docs/task-spec.md`](docs/task-spec.md)。

## 保证与实现

- **逐字段零差异**：快速路径和参考路径均为每个字段独立解析、校验、回写；
  独立 Python oracle 不调用 C++，验收逐字节比较两者输出。
- **列宽守恒**：字段起止列来自格式说明；输出行宽、字段边界和阅读器语法在
  常规、极端、边界和规范化批次上逐行检查。
- **负零与指数不退化**：保留模式直接保留有符号零、指数记号和系数末位，不经过
  二进制浮点或默认流格式转换。
- **吞吐与尾耗时**：默认模式在全部列均为保留拼写时走零分配直通校验，避免逐
  字段临时字符串。参考路径模拟旧流程的逐字段重复解析与串流回写。
- **流式内存**：输入、输出均为固定缓冲；逐视场聚合超过 32,768 个键时自动排序
  落盘并归并，分片文件放在输出归档同目录，不依赖系统临时盘。
- **分块确定**：读取器只按换行边界处理，分块大小不参与语义、排序或格式决策；
  任意切分下回写文本与差异清单逐字节一致。
- **有界差异定位**：JSONL 差异记录逐条流式写出，每条包含行号、字段名、列起止、
  期望文本和实际文本；内存只保留计数，不以丢弃条目换上限。
- **可追溯版本标注**：处理成功后才原子安装摘要，摘要绑定实际批次 SHA-256、
  格式说明 SHA-256、列布局 SHA-256、平台版本和阅读器版本；失败批次不会留下
  摘要。

## 最近一次验收指标

同一台共享宿主、同一输入顺序，参考路径为逐字段独立往返基线：

| 批次 | 吞吐倍数 | 逐行 p95 倍数 | 1024 行批次 p95 / max 倍数 | 峰值 RSS |
|---|---:|---:|---:|---:|
| 常规 12 万行 | 14.57× | 37.06× | 13.51× / 12.20× | 7.12 MiB |
| 极端 4 万行 | 19.35× | 73.23× | 17.70× / 17.32× | 5.91 MiB |

内存扩展批次均为 40,000 个视场：4 万行峰值 13.42 MiB，16 万行峰值
15.88 MiB，增幅 `1.18×`；常规与极端批次的独立 oracle 对账差异均为 0。

基准同时记录墙钟与线程 CPU 时间。吞吐使用整批墙钟；逐行 p95 使用稳态墙钟；
单次调用尾耗时使用 1024 行批次调用的墙钟 p95/max，并另报 CPU 时间以区分共享
宿主调度尖峰。所有原始读数都在验收报告与 `bench-*.json` 中。

## 工程结构

```text
include/nightwatch/        公共接口、定宽字段与流式读写类型
src/archive.cpp            格式说明、十进制模型、批处理、对账、基准
src/sha256.cpp             批次/格式/输出指纹
tools/cli_main.cpp         nightarchive 命令行
tools/bench_main.cpp       nightarchive_bench 基准命令行
tools/nwlib.py             独立 Python 格式/十进制实现
tools/oracle.py            独立逐字段 oracle
tools/generate_corpus.py   确定性语料生成器
tools/verify_acceptance.py 47 项端到端验收
tests/test_core.cpp        边界十进制、SHA-256、分块与回写一致性单测
scripts/run_acceptance.sh  一键构建、生成、对账与验收
```
