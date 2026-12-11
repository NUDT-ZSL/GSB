# Control Network Stream Ingest

面向测量控制网数据接入口的 C++17 流式 XML 合并内核。它把首尾拼接、按任意网络节奏
到达的多份控制网标记文档增量解析为逐标记身份账、控制点/连边归属、文档拒绝裁决和
可回查的点号索引。

工作区最初没有现成语料或内核，因此工程同时提供固定种子生成器、独立整段 Python
oracle、逐项流式对账器与一键验收。C++ 解析器直接使用系统 Expat 运行时；仓库内
`third_party/expat/` 只是当前镜像缺少开发头文件时的构建回退。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

最近一次完整运行结果：

```text
baseline: 17,828,146 bytes, 1,536 documents, 132,458 accepted markers
          31.50 MiB/s, document p99 = 0.715 ms, peak RSS = 5.92 MiB
triple:   53,486,824 bytes, 4,600 documents, 397,348 accepted markers
          30.30 MiB/s, document p99 = 0.795 ms, peak RSS = 5.96 MiB
triple/baseline: throughput = 0.962x, peak RSS = 1.007x
whole/byte/name/utf8/attribute/entity/burst: marker mismatches = 0
ACCEPTANCE PASS
```

完整机器可读报告在
[`artifacts/acceptance/acceptance_report.json`](artifacts/acceptance/acceptance_report.json)，
人读摘要与性能数据分别在
[`artifacts/acceptance/summary.txt`](artifacts/acceptance/summary.txt)、
[`artifacts/acceptance/bench-baseline.json`](artifacts/acceptance/bench-baseline.json) 和
[`artifacts/acceptance/bench-triple.json`](artifacts/acceptance/bench-triple.json)。

## 构建与测试

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build --parallel "$(nproc)"
ctest --test-dir build --output-on-failure
```

可执行文件：

- `build/controlnet`
- `build/control_net_ingest`
- `build/gsb_controlnet`

三者行为相同。当前环境 PATH 中的 `g++` 可能是失效的包装器，因此 CMake 默认使用
`/usr/bin/g++`。

## 生成语料

```bash
./build/controlnet generate \
  --out artifacts/corpus/baseline.xml \
  --manifest artifacts/corpus/baseline.manifest.json \
  --scale 1 --seed 20261211

./build/controlnet generate \
  --out artifacts/corpus/triple.xml \
  --manifest artifacts/corpus/triple.manifest.json \
  --scale 3 --seed 20261211
```

基准档至少 16 MiB、800 份文档；生成器实际生成约 17 MiB、1,536 份。三倍档按字节和
文档份数同步扩大到约 3 倍。语料覆盖：

- 中文站名、中文元素名和中文属性名；
- 多层命名空间继承、默认命名空间声明与取消；
- 同一 URI 的 `cn`/`n`/`x`/`网` 前缀别名；
- 同一前缀 `x` 在不同作用域绑定不同 URI；
- 同一本地名在不同 URI 下的身份拆分；
- 控制点改名元素 `controlPoint`/`point`/`控制点`；
- 连边改名元素 `edge`/`measurementEdge`/`连边`/`测量连边`；
- 零控制点、单标记、仅叶节点文档；
- 未闭合属性、结束标签不匹配、未定义实体、截断根和非法属性等畸形文档。

## 解析

```bash
./build/controlnet parse \
  --input artifacts/corpus/baseline.xml \
  --arrival burst \
  --markers markers.jsonl \
  --documents documents.jsonl \
  --points points.jsonl \
  --edges edges.jsonl \
  --lookup lookup.tsv \
  --rejected rejected.jsonl \
  --audit audit.json
```

`--arrival`：

- `whole`：大块到达；
- `byte`：逐字节；
- `name`：在元素名内部多字节 UTF-8 字符处截断；
- `utf8`：在任意多字节 UTF-8 字符内部截断；
- `attribute`：在属性值内部多字节字符处截断；
- `entity`：在 `&...;` 实体引用中部截断；
- `burst`：`1/3/7/.../65536` 字节长短块交替；
- `fixed`：配合 `--chunk-size` 固定块长。

`--pending-trace FILE` 输出每个到达边界的活跃片段快照。`--discard` 只做处理并输出
审计，不落明细，用于资源压测。

## 基准与回查

```bash
./build/controlnet bench \
  --input artifacts/corpus/triple.xml \
  --arrival burst --repeat 3 \
  --out triple-bench.json

./build/controlnet lookup \
  --index lookup.tsv \
  --code CP-00097-0001
```

`bench` 报告合并吞吐、逐文档 `p50/p95/p99/max` 耗时和进程 `VmHWM`。`lookup` 同时
返回已采信点和段级拒绝点：来源文档、规范名、绝对字节区间、拒绝原因，以及拒绝后
续接采信进入的文档序号。

## 输出语义

- 所有明细区间为源字节流内的绝对左闭右开区间 `[begin,end)`。
- XML 命名身份按 `{namespace URI}local-name` 扩名归并；前缀只是本次绑定的别名，
  不进入身份键。
- 默认命名空间 `xmlns="..."` 与 `xmlns=""` 取消按 Expat 作用域规则解析。
- 每个文档独立持有 Expat 状态。遇到语法错误时只拒绝当前文档，下一行首
  `<?xml` 声明开启新文档；拒绝区间止于下一文档起点之前。
- 被拒文档中错误前已经完成的标记和点号作为 `partial_*` 证据保留，但不进入采信账。
- `next_accepted_document` 明确给出拒绝段之后第一份被采信文档。
- 挂起片段以 `P-<kind>-<start>` 稳定编号；活跃集和打开/收束计数全量维护，历史明细
  有界留存，完整逐边界快照由 `--pending-trace` 提供。

完整协议见 [`docs/protocol.md`](docs/protocol.md)。

## 实现要点

- Expat `XML_ParserCreateNS` + namespace triplet，自动处理 UTF-8 跨块、实体解码、
  命名空间继承/取消和前缀别名。
- 当前文档增量送入 Expat，文档之间按行首 XML 声明分帧；错误不会污染下一解析器状态。
- 开始/结束标记的绝对区间来自 Expat 当前字节索引与当前事件字节数，必要时按引号
  感知的标签扫描回退。
- 点号和连边只从控制网 URI 中的已识别元素投影；其他命名空间的同名 `edge` 保留为
  独立身份，不误记为控制连边。
- 逐文档结论完成后立即落盘并释放，峰值内存不随总文档数增长；基准与三倍档常驻内存
  基本持平。
- `tools/reference_oracle.py` 独立整段读取并使用 Python Expat 重建参照；
  `tools/compare_ledger.py` 流式比较身份、区间、拒绝与端点归属。

## XML 实体说明

Expat 按 XML 1.0 解码属性值和文本中的预定义实体与字符引用，解码结果参与观测值和
站名结论。XML 1.0 不允许实体引用出现在元素/属性 QName 的词法位置，因此这类字节会
被判为畸形文档而只拒绝当前段，不会被猜测成相邻元素名；该隔离行为与整段 oracle
一致。

## 目录

```text
CMakeLists.txt
include/cnnet/             公共模型与解析接口
src/                       Expat 流解析、分帧、挂起追踪、生成器、JSON
tests/test_core.cpp        跨切分、命名空间、拒绝隔离测试
tools/reference_oracle.py  独立整段参照
tools/compare_ledger.py    逐标记/点号/连边/拒绝对账
tools/verify_acceptance.py 端到端验收
scripts/run_acceptance.sh  一键构建与验收
docs/protocol.md           文档协议与输出契约
artifacts/                 语料、报告、bench 与对账摘要
```
