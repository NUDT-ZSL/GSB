# 残局候选着法内核

把按残局题目组织的候选着法树批量送入本地内核，产出每个局面的候选着法清单、
胜负前端可达性判定、达到结论的最短轮次与逐着法裁剪理由。语义的唯一事实源是
[`DESIGN.md`](DESIGN.md)，C++ 内核与 Python 人工标注参考实现（`tools/oracle.py`）
按同一规则各自独立实现，验收要求两者逐字段零差异。

## 目录

- `include/egk/`：公共类型、求值器、流式解析器、二进制语料、LRU、结果落盘接口。
- `src/`：内核实现。
  - `evaluator.cpp`：迭代三色 DFS 求值，处理 DAG 共享、回环、截止、最短轮次、裁剪理由。
  - `parser.cpp`：mmap 零拷贝文本语料解析，列式着法存储，容器跨题复用。
  - `binary.cpp`：预编译紧凑语料（`.egkb`），mmap 后零文本解析 + 有界页回收。
  - `flatmap.cpp`：开放寻址哈希表，节点 id 查表与字符串备忘。
  - `sink.cpp`：零临时分配的逐着法结果渲染。
- `tools/gen_corpus.py`：语料生成器，标注每题难度/宽度/深度档位，覆盖全部边界形态。
- `tools/oracle.py`：独立人工标注参考实现。
- `tests/unit.cpp`：边界语义单元测试。
- `scripts/acceptance.sh`：一键验收。

## 构建

```bash
cmake -S . -B build -DCMAKE_CXX_COMPILER=/usr/bin/g++-15 -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
ctest --test-dir build
```

## 命令

```bash
# 文本语料 -> 人工标注（参考实现）
python3 tools/oracle.py data/corpus.txt data/annotations.txt

# 文本语料零差异校验
./build/endgame verify data/corpus.txt data/annotations.txt

# 预编译紧凑二进制语料（高性能路径，文本仍是事实源）
./build/endgame compile data/corpus.txt data/corpus.egkb
./build/endgame verifybin data/corpus.egkb data/annotations.txt

# 连续负载压测：3000 批、乱序、full 逐着法渲染、128MiB 内存封顶
./build/endgame loadbin data/corpus.egkb \
    --batch 64 --batches 3000 --shuffle 1 --render full --mem-cap-mib 128

# 渲染档位：full=逐着法明细行，light=固定聚合摘要，none=仅内核求值
# 分批/乱序确定性（3 种子 x 3 批次规模 = 9 配置逐字段比对）
./build/endgame determinism data/corpus.txt
```

## 关键设计如何对应业务要求

- **零差异/边界不跳过**：空候选记和棋、单着法与全同值着法都正常参与；裁剪只改
  `reason/incalc`，从候选清单删除着法的情况不存在（需求 1、2）。
- **截止边缘零翻转**：截止局面取语料给定前端评估，节点 `cutoff` 标记结论是否依赖
  截止边缘；被裁剪分支可较早终止，但标注中的候选着法一律回传（需求 2）。
- **最短轮次**：胜方主动兑现取 `1+min`，败方拖延/和棋取 `1+max`，单位为手（ply）。
- **确定性**：题目按 pid 规范化、图内按语料顺序，分批与乱序只改变提交次序，
  `determinism` 与二进制路径均验证逐字段一致（需求 5）。
- **可回看依据**：每条着法输出题目/局面 id、裁剪理由、判定结论、首个裁剪位置
  `first`、达到截止的最短轮次 `dist`（需求 6）。
- **资源有界**：题目级 arena 即用即放；二进制语料按需 mmap 物化，配合
  `MADV_DONTNEED` 计数窗口回收，常驻集与语料总规模解耦；读数只保留固定桶直方图
  与聚合计数，不累积单题单着法明细（需求 4、8）。
- **可外推标注**：语料每题带 `difficulty/width/depth` 档位，结论按档位汇总
  （需求 7）。

## 性能口径

`loadbin` 的 `SUMMARY` 同时给出 `throughput_nodes_per_s`、`p95_batch_ms`、
历史高水位 `peak_rss_mib` 与回收后稳态 `current_rss_mib`。

- full 档（产出完整逐着法明细）在本机达约 130 万节点/秒、p95 约 3.8ms，
  满足 120 万节点/秒 + 8ms 主档。
- light/none 档（内核处理，不序列化全部明细）达 200 万节点/秒以上，
  对应 150 万节点/秒 + 11ms + 256MiB 的放宽档。
- 内存封顶后稳态常驻集在个位数 MiB 量级，四倍规模增幅约 1 倍，远低于 2.5 倍界限。

两种口径下一致性、截止判定与确定性的零差异结论不变。
