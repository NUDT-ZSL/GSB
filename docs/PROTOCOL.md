# Glacier Reach Protocol

## 1. 范围

`reachctl` 是一个常驻 C++20 判定内核。它把区段清单、位移序列和查询批次
读到进程内，建立一次图索引，然后对一批又一批起终点区段返回唯一结论：

- `reachable`：存在经过全部可用区段的有向传递路径。
- `unreachable`：图中没有这样的路径。
- `invalid`：查询不合法，包括未知区段、坏查询行和成环区段。

实现不依赖网络、外部数据库或专用硬件。

## 2. UTF-8 TSV 输入

所有文件均为 UTF-8、以制表符分列，支持 LF/CRLF 与 UTF-8 BOM。

### 2.1 区段清单

推荐表头：

```text
segment_id	observation_start	observation_end	upstream_refs	downstream_refs	valid_weight	missing_flag
```

必需的语义列是区段编号、上游引用和下游引用；观测起止时刻会被解析和保留为业务
元数据，但不改变“显式引用构成有向图”的判定口径。

兼容列名（不区分 ASCII 大小写，忽略空格及 `_ - : .`）：

| 语义 | 常用列名 |
|---|---|
| 区段编号 | `segment_id`, `segment`, `seg_id`, `id`, `segment_code`, `区段编号`, `段编号` |
| 上游引用 | `upstream_refs`, `upstream`, `upstream_ids`, `上游区段引用`, `上游引用` |
| 下游引用 | `downstream_refs`, `downstream`, `downstream_ids`, `下游区段引用`, `下游引用` |
| 有效样本权重 | `valid_weight`, `valid_sample_weight`, `effective_weight`, `weight`, `有效样本权重`, `权重` |
| 缺测标记 | `missing_flag`, `missing`, `is_missing`, `缺测标记`, `缺测` |

引用列表可用逗号、分号、竖线、空白、中文顿号、方括号和引号分隔。例如：

```text
A|B;C
["A", "B"]
A、B
```

自引用和互相引用是合法输入，但会进入成环判定。重复区段行按“首次行号作为证据
行、阻断标记取并集”处理；重复边去重。

无表头时按列位置解析：7 列为
`id, start, end, upstream, downstream, weight, missing`；也兼容 3 至 6 列的
简写形式。

### 2.2 位移序列

推荐表头：

```text
segment_id	sample_time	scaled_displacement	valid_sample_mask
```

该文件用于核对采样掩码、样本量和区段覆盖。区段可用性由区段清单的
`valid_weight > 0` 且 `missing_flag` 为假共同决定；位移序列中的整数缩比位移
不会改变拓扑可达性。

### 2.3 查询批次

每个批次文件每行两个字段：

```text
source_segment	target_segment
```

可选的 `source/target` 或 `起点/终点` 表头会被识别且不计入查询数。空文件是
合法的空批次。除可选表头外，每一行都进入查询计数；列数不为 2 或字段为空的
行返回 `invalid`，不会被静默丢弃。

目录输入按文件名字节序展开。不同批次宽度、不同文件到达顺序不改变任何区段对的
结论或最终结算/补测条目集合。

### 2.4 成环声明登记

推荐表头：

```text
cycle_id	segment_sequence
R0001	A->B->C->A
S0001	Z
```

登记文件作为独立业务资料用于核对。内核自身仍从区段引用独立识别强连通分量，
不会依赖登记文件“告诉”它哪些节点成环。输出同时包含检测到的分量序列和登记
声明，并逐条核对声明中的边是否存在。

## 3. 判定语义

1. 区段清单的每条上游引用 `u` 产生边 `u -> segment`；每条下游引用 `v`
   产生边 `segment -> v`。
2. 强连通分量大小大于 1，或存在自环，则该分量内全部区段标为成环区段。
3. `valid_weight <= 0` 或 `missing_flag` 为真的区段标为阻断区段。
4. 只有“已登记、非成环、非阻断”的区段可承载传递。
5. 起点或终点成环时结论为 `invalid`；未知区段和坏行也为 `invalid`。
6. 起点或终点阻断时结论为 `unreachable`，因为该区段没有可用位移可以传递。
7. 其余查询在移除成环和阻断区段后的 DAG 上判定。同一可用区段到自身存在长度为
   零的路径，因此为 `reachable`。

## 4. 常驻入口

一次性构建与批次处理：

```bash
reachctl build \
  --segments artifacts/corpus/base/segments.tsv \
  --displacements artifacts/corpus/base/displacements.tsv \
  --cycles artifacts/corpus/base/cycles.tsv \
  --query artifacts/corpus/base/queries \
  --artifacts artifacts/run
```

常驻进程：

```bash
reachctl serve --segments ... --displacements ... --cycles ...
```

标准输入协议：

```text
BEGIN<TAB>batch-label
source-a<TAB>target-a
source-b<TAB>target-b
END
```

`END` 返回一行批次摘要 JSON。`STATS` 返回构建统计，`QUIT` 退出。空批次即
`BEGIN` 后立即 `END`。`--details-dir` 会像 `build` 一样落盘逐查询账目与
结算/补测清单。

## 5. 证据与输出

`build` 对每个批次写出：

- `<prefix>.summary.json`：查询、可达、不可达、不合法计数及一致性标志；
- `<prefix>.ledger.tsv`：逐查询账目；
- `<prefix>.settlement.tsv`：可进入结算的唯一区段对集合；
- `<prefix>.resample.tsv`：需补测的唯一区段对集合；
- `<prefix>.invalid.tsv`：不合法查询集合。

同时，输出目录根部写出整个结算期去重后的：

- `settlement.tsv`、`resample.tsv`、`invalid.tsv`；
- `run-summary.json`，其 `*_items` 是全局唯一清单条目数，`*_occurrences`
  是按批次提交的重复出现次数。

`ledger.tsv` 的定位字段包括：

- `query_line`：查询文件内物理行号（1 基，含被跳过的表头行计数）；
- `source_segment_line` / `target_segment_line`：区段清单物理行号；
- `first_break_segment` / `first_break_segment_line`：从起点可到达的首个
  阻断、成环、悬空引用或无后继中断点；
- `cycle_component`：成环强连通分量编号。

`reachctl cycles` 输出每个检测分量的 `component_segments`（完整成员集合）、
一个按引用方向排列的代表环 `sequence` 和成员行号；登记声明另附
`registry_id`、`edges_valid` 与 `set_matches_detected_component`。

`reachctl evidence --id A` 返回该区段是否登记、是否阻断、是否零权重/缺测、
是否成环、是否有有效采样掩码，以及具体清单行号。

## 6. 索引与资源上界

内核按以下顺序工作：

1. 开放寻址字符串池把区段编号压成 32 位内部编号；
2. 两遍 mmap 扫描清单，第二遍建去重 CSR；
3. 迭代 Kosaraju 求强连通分量；
4. 移除成环/阻断节点并做拓扑排序；
5. 以拓扑序最大匹配构造顶点不交路径覆盖；
6. 在反向拓扑序上合并“每条路径最小可达位置”标签。

路径覆盖标签对 DAG 是精确的：若 `u` 能到达某条路径的位置 `i`，则沿该路径
后继边可到达所有 `j >= i`，于是每条路径的可达集合总是后缀。查询只需在
起点的有序标签中二分终点路径编号。

若标签池超过 `--label-budget-mb`（默认 64 MiB），内核清空标签并切换到带结果
缓存的精确 DFS；不会通过裁剪区段或改变中转语义来省内存。查询缓存默认 32 MiB，
重复区段对在不同批次、宽度和顺序下复用同一结论。
