# GSB 航道测点管制归属复核系统（gsb-channel）

面向航道交图前的逐点归属复核：把航迹采样与碍航物定位测点，对禁航区、
限速区、锚地等管制多边形做**精确整数几何**的逐点归属，输出区域编号、
需人工复核标记与可追溯的边界序号；支持图幅切分不变性、修订批次影响
范围核算、百万级点/数百多边形的连续批次吞吐与内存约束。

原始题面保存在 [`docs/TASK.md`](docs/TASK.md)，数据格式与判定语义的唯一
合同是 [`docs/SPEC.md`](docs/SPEC.md)。全部验收证据在
[`reports/acceptance/acceptance.md`](reports/acceptance/acceptance.md)
（由 `tools/acceptance.py` 生成）。

## 一键复现验收

```bash
bash scripts/run_acceptance.sh
```

该脚本依次：用系统 `g++`（自动绕过 PATH 中失效的 `g++` 包装）构建
`build/gsb-channel`；运行 C++ 已知答案测试；用固定种子重新生成全部确定性
数据集；运行完整矩阵（正确性零差异、三种切分一致性、证据可对应性、修订
不变量、500 批性能/分位/内存、4 倍点内存、恶劣档位降幅），并写出：

- `reports/acceptance/acceptance.json` / `acceptance.md`：逐项 PASS/FAIL；
- `reports/acceptance/diff-list*.json`：差异清单（预期为空）；
- `reports/perf/*.json`：每批纳秒样本、分位、吞吐、峰值 RSS；
- `reports/revision-impact.json`、`reports/revision-ledger.json`；
- `reports/run-registry.jsonl`：每轮“数据集版本 × 图幅切分配置”成对留痕。

仅重建与内置自测：

```bash
./build.sh && ./build/gsb-channel selftest && make test
```

## 命令行

```bash
# 逐点复核（输出 decisions.jsonl，并可选写运行留痕 manifest）
./build/gsb-channel review --bundle data/corpora/corpus_std \
  --cut cut-grid-coarse --out /tmp/decisions.jsonl \
  --manifest /tmp/manifest.json --dataset-version ds-std --threads 16

# 连续批次性能/内存基准（--stream 为分块流式读入，内存不随单批点数增长）
./build/gsb-channel bench --bundle data/corpora/corpus_perf \
  --batches 500 --warmup 5 --threads 16 --stream --json reports/perf/baseline-bench.json

# 修订批次受影响图幅/区域清单
./build/gsb-channel impact --bundle data/corpora/corpus_rev/base \
  --revisions data/corpora/corpus_rev/revisions.json \
  --cut cut-grid-coarse --out reports/revision-impact.json

# 按批次回查影响清单与运行留痕
python3 tools/query_ledger.py RB-001
python3 tools/query_ledger.py --list
```

## 目录结构

```
src/channel.hpp / channel.cpp  几何谓词、空间索引、并行判定、基准、影响核算、自测
src/main.cpp                   review / bench / impact / selftest CLI
src/json.hpp                   零依赖 JSON 解析（cuts.json / revisions.json）
tests/test_geometry.cpp        已知答案契约测试（链接核心，等价于 selftest）
tools/gen_corpus.py            确定性数据集生成器（常规/恶劣/性能/4倍/修订/三种切分）
tools/channel_reference.py     独立 NumPy 参考 oracle（逐边向量化、无空间索引）
tools/acceptance.py            验收编排与报告生成
tools/query_ledger.py          修订批次事后回查
scripts/run_acceptance.sh      一键构建+生成+验收
docs/SPEC.md                   格式与判定语义规约
data/corpora/                  生成的数据集包（可由生成器重建）
reports/                       验收报告、性能指标、修订台账、运行登记
```

## 判定语义要点（与独立参考逐点一致）

- 坐标为整数万分之一度；方向叉积用 `__int128`，全程无浮点。
- 边序号始终对应输入原始边（0 基 `edge_index` 与面向审核员的 1 基
  `edge_no`），退化边、重复顶点、自相接触环不做清洗，保证可追溯。
- 点在闭线段上用 `orient==0` 加包围盒精确判定；内部奇偶用半开顶点规则
  `(y1>py)!=(y2>py)` 与精确交点符号判定，自接触/捏合点由接触边集合与
  非相邻边/重复顶点规则显式标记。
- `review=1` 当且仅当：点落在任一多边形边界上（`boundary`，含
  `self_contact`），或属于至少两个不同区域（`multi_region`）。多区域时
  主归属取确定性的最小区域编号，绝不依赖遍历顺序。
- 每个复核点必须带 `boundary_edges`：有接触边时给全部接触边
  （`role=contact`）；纯面积重叠冲突给射线实际跨过的边（`role=ray_cross`）。
  验收脚本对每条边独立重算对应关系，违例数必须为 0。
- 图幅切分只用于图幅归属与影响清单，不参与几何判定，因此三种切分下
  逐点结论完全一致。

## 性能与内存设计

- 全局二维边网格（保守包围盒登记）做边界接触候选；多边形包围盒网格 +
  每多边形局部 y 桶做射线奇偶候选；热循环为扁平数组与 `__int128` 谓词。
- 持久化线程池跨 500 批复用，按点区间并行；JSON 序列化同样并行并按
  4096 行子块缓冲，证据 arena 按子块复用，避免每批线程创建与大缓冲。
- `bench --stream` 以 20 万点分块读入 `points.tsv` 并即时处理，峰值 RSS
  不随单批 1M→4M 增长；多边形索引只加载一次，对应“数据集版本固定、
  连续提交复核批次”的运行形态。
- 实测（本机 Intel i7-14650HX / Ubuntu 26.04，24 逻辑核，与其他任务
  并发的共享环境；数值以 `reports/acceptance/acceptance.json` 与
  `reports/perf/*.json` 为准）：基线 100 万点 × 338 多边形 × 500 批流式
  运行吞吐 14.70 批/秒、p95 77.7 ms、最大 101.7 ms、峰值 RSS 23 MiB
  （门槛 6 批/秒、p95 ≤120 ms、max ≤900 ms、≤320 MiB，全部一次通过）；
  400 万点档峰值 RSS 与基线持平（增幅 0）；4000 顶点/约 30% 退化自接触档
  相对常规档吞吐降幅 22.1%（门槛 ≤45%），p95 105 ms，RSS 36 MiB。

## 修订影响与留痕

- `revisions.json` 的 `add_polygon / delete_polygon / modify_vertices`
  批次由 `gsb-channel impact` 汇总 `affected_regions`（与操作涉及区域
  严格一致）、`affected_polygons` 与按切分包围盒相交得到的
  `affected_sheets`。
- 验收逐点比较修订前后版本：所有结论变化点都必须同时落在受影响区域与
  受影响图幅内；清单外区域/图幅差异点数为 0（三个批次分别 91/310/289
  个变化点，`unexplained=0`）。
- 每轮 `review` 的 manifest 与 `reports/run-registry.jsonl` 成对保存
  数据集版本（含文件 sha256）与图幅切分配置（含切分哈希）；
  `reports/revision-ledger.json` 把批次与受影响图幅/区域、前后决策路径
  关联，可按批次事后回查，并可据此把跨切分差异归因到切分变化或数据变化。

## 测试与独立参考

- C++ 侧 16 个已知答案用例覆盖正方形、边中点/角点、重复顶点与零长度
  退化边、双叶自接触捏合、跨区域面积重叠与共边冲突（`gsb-channel selftest`
  与 `make test`）。
- Python 参考 `tools/channel_reference.py` 用 NumPy 对每条边向量化、
  不使用空间索引，是独立实现的真值路径；常规档 7,714 点、恶劣档
  108,252 点（6 个精确 4000 顶点多边形、29.4% 零长度边）以及修订四个
  版本 6,191 点均与 C++ 引擎零差异；百万档在确定性 2 万点分层样本上
  零差异。
