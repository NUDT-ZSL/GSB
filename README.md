# NightPatrol 夜间巡查批量求值内核

NightPatrol 是一套从零构建的 C++20 批量布尔表达式求值内核，用于夜间巡查前判定每个目标对每个巡查视场的可见性。工程同时提供：

- 编译期表达式解析与可复用求值器；
- 逐目标 × 逐视场结果向量、逐视场命中清单和稳定归属；
- 视场表达式条目位置、目标/视场证据查询；
- 调用方独立参考输入对账与首个差异定位；
- 不共享 C++ 归约代码的 Python 独立 oracle 和确定性语料生成器；
- GoogleTest 单元测试、4000 批次性能/尾延迟/内存验收器。

当前工作区已在本机完成一键验收：`132/132` 项检查通过，`scripts/run_acceptance.sh` 返回 0。

## 快速开始

```bash
bash scripts/run_acceptance.sh

# 或分步执行
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build -j"$(nproc)"
ctest --test-dir build --output-on-failure
python3 tools/generate_corpus.py --out artifacts/corpus
python3 tools/verify_acceptance.py --root . --corpus artifacts/corpus --build build --out artifacts/runs
```

验收产物位于 `artifacts/runs/`：`acceptance-report.json` 保存全部检查和指标，`summary.txt` 为人读摘要，`bench-*.json` 保存每批延迟样本；`results/`、`oracle/`、`queries/`、`reconcile/` 保存逐数据集对照和查询证据。

本机 GoogleTest 未通过系统包安装时，脚本会自动使用已解压到 `/tmp/gtest-local/usr` 的用户态 GoogleTest；CMake 也支持 `find_package(GTest)`，找不到时通过 `FetchContent` 获取 v1.17.0。Python 工具仅使用标准库。

## 输入协议

核心输入是 UTF-8 JSON，schema 为 `nightpatrol-batch/v1`：

```json
{
  "schema": "nightpatrol-batch/v1",
  "batch_id": "NIGHT-001",
  "targets": [
    {"id": "T-0001", "brightness": 120.5, "azimuth": 355.0,
     "altitude": 42.0, "time": "22:30", "marker": 7}
  ],
  "views": [
    {"id": "VIEW-NORTH",
     "expression": "((brightness >= 100) AND (azimuth BETWEEN 350 AND 10) AND (time BETWEEN \"20:00\" AND \"05:00\") AND (marker & 1))"}
  ]
}
```

完整字段别名和语法见 `docs/PROTOCOL.md`。支持 `AND/OR/NOT`、`&&/||/!`、中文 `与/且/或/非`、嵌套括号、比较符、`BETWEEN`、`IN [low, high]`、跨零点/跨 360° 区间、整数标记位和常量。视场数组顺序即表达式条目位置；输出包含零基 `entry_index`、一基 `entry_position` 以及源文件 `byte_offset/line/column`。

## 命令行

```bash
./build/nightpatrol evaluate --input artifacts/corpus/edge-single/batch.json \
  --output /tmp/result.json --summary-out /tmp/summary.json

./build/nightpatrol query-view --input artifacts/corpus/nested-deep/batch.json \
  --view V-NESTED-HAND-00 --output /tmp/view-query.json

./build/nightpatrol query-view --input artifacts/corpus/edge-single/batch.json \
  --view 1 --target T-SOLO --output /tmp/miss.json

./build/nightpatrol query-target --input artifacts/corpus/dense/batch.json \
  --target T-000000 --output /tmp/target-query.json

./build/nightpatrol reconcile --main artifacts/corpus/edge-single/batch.json \
  --reference artifacts/corpus/edge-single/reference.json \
  --diff-out artifacts/runs/reconcile/edge-single.diff.json

./build/nightpatrol_bench --profile perf --batches 4000 --warmup 64 --out /tmp/perf.json
```

`reconcile` 完全一致返回 0；判定差异返回 3；仅输入数据不一致返回 4；用法或输入错误返回 2。查询命令重新运行同一确定性内核并附叶子条件证据，因此与同轮 `evaluate` 输出逐条对应。

## 独立参考与验收口径

`tools/oracle.py` 是独立 Python 参考实现，拥有自己的 tokenizer、递归下降解析器和求值器，不调用 C++。`tools/generate_corpus.py` 用固定种子生成空批、单目标、恒真/恒假、同目标多视场重复命中、三层以上嵌套、约 95% 命中的密集批，以及 1024×16 到 4096×64 的四倍组合。

验收器逐单元格比较目标结果向量，并逐视场比较命中索引和 ID，要求零差异；同时执行查询回读、参考变异和输入数据变异，验证首个差异目标/视场及退出码。

吞吐按叶子谓词 × 目标数计数：

```text
atom_condition_evaluations = Σ_batch Σ_view (target_count × expression_atom_count)
target_view_cells          = Σ_batch (target_count × view_count)
```

最近一次完整运行结果：常规 4000 批 p99 4.019 ms、max/median 5.09、叶子条件吞吐 150.1M/s、RSS 5.12 MiB；密集 4000 批 p99 3.823 ms、尾比 3.92、吞吐 153.7M/s；4× 组合 p99 3.989 ms、尾比 2.65、吞吐 153.7M/s。门限为 p99 ≤ 12 ms、max/median ≤ 8、RSS ≤ 96 MiB、叶子条件吞吐 ≥ 120M/s；4× 内核 RSS 增幅 1.108×（门限 1.6×），流式 CLI 四倍档峰值约 10.1 MiB。

## 代码结构

- `include/nightpatrol/`：模型、表达式、求值器、查询、对账和 RSS 接口；
- `src/`：JSON 解析、表达式编译、批次加载、位图求值、证据查询、对账和 RSS；
- `tools/cli_main.cpp`：`nightpatrol` 命令行；
- `tools/bench_main.cpp`：连续批次基准和统计；
- `tools/oracle.py`：独立整批参考求值器；
- `tools/generate_corpus.py`：确定性语料与参考生成；
- `tools/verify_acceptance.py`：132 项端到端验收；
- `tests/test_core.cpp`：GoogleTest 单元测试；
- `scripts/run_acceptance.sh`：一键构建与验收。
