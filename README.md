# GSB 航道几何流式接入内核

面向航道测量员与航段图交付审核员的 C++17 单进程流式解析内核。它把多份首尾拼接、
按网络节奏任意切块的 UTF-8 航道几何文档接入本地内核，逐元素给出路径、文本类别、
定稿内容、绝对字节区间、拒绝账目和文档续接落点。

工程从空工作区构建，不依赖第三方解析库、外部服务或网络。固定种子可重新生成
基线、三倍和故障语料，独立 Python 整段 oracle 与自动验收器位于 `tools/`。

## 快速验收

```bash
./scripts/run_acceptance.sh
```

脚本会：

1. 用系统 `/usr/bin/g++` 和 CMake 构建 `gsb_core`、`gsb`、`gsb_tests`；
2. 运行 CTest 与内核单元测试；
3. 生成不少于 8 MiB、1500 份文档的基线流和约三倍的扩展流；
4. 生成包含四类语法故障的隔离语料；
5. 用独立 Python 整段 oracle 复核逐元素路径、文本、属性、空元素、重复 ID 和区间；
6. 跑逐字节、标签中部、属性引号内部、多字节字符内部、突发长短块五类到达方式；
7. 跑 64 KiB 块尾时延、吞吐和业务进程峰值 RSS；
8. 把结果写入 `artifacts/acceptance/acceptance_report.json`。

最近一次完整验收结果：

```text
baseline: 8,389,195 bytes, 1,851 documents, 137,714 elements
          49.10 MiB/s, 64 KiB p99 = 2.196 ms, peak RSS = 5.91 MiB
triple:   25,168,056 bytes, 5,524 documents, 410,994 elements
          50.23 MiB/s, 64 KiB p99 = 2.257 ms, peak RSS = 6.82 MiB
五类切分逐元素差异：0
四类拒绝账目：全部出现且切分不变
ACCEPTANCE ALL CHECKS PASSED
```

报告同时记录字符还原保真度为 `1.0`，三倍 RSS 为基准的 `1.154x`，三倍吞吐为
基准的 `1.023x`。

## 构建

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build --parallel "$(nproc)"
./build/gsb_tests
ctest --test-dir build --output-on-failure
```

可选目标：

```bash
cmake --build build --target generate-baseline
cmake --build build --target generate-triple
```

## CLI

### 解析

```bash
./build/gsb parse \
  --input artifacts/corpus/baseline.xml \
  --arrival burst \
  --out result.jsonl \
  --audit audit.json
```

`--arrival` 可取：

- `fixed`：固定块长，配合 `--chunk-size N`；
- `byte`：逐字节；
- `tag-mid`：在标签中部截断；
- `attr-quote`：在属性引号内部截断；
- `utf8`：在多字节 UTF-8 字符内部截断；
- `burst`：64 KiB、极小碎块、长块交替。

`--canonical` 输出紧凑、稳定的逐元素 JSONL，供跨切分逐字节比较；`--discard`
不产生元素输出；`--pending` 在每个到达边界输出挂起快照。

### 生成

```bash
./build/gsb generate \
  --out artifacts/corpus/baseline.xml \
  --audit artifacts/corpus/baseline.manifest.json \
  --scale 1 \
  --seed 20261211

./build/gsb generate \
  --out artifacts/corpus/faults.xml \
  --audit artifacts/corpus/faults.manifest.json \
  --scale 1 \
  --seed 20261211 \
  --faults \
  --minimum-bytes 400000 \
  --minimum-documents 120 \
  --minimum-elements 2000
```

### 基准

```bash
./build/gsb bench \
  --input artifacts/corpus/baseline.xml \
  --chunk-size 65536 \
  --repeat 5
```

输出包含合并吞吐、`p50/p99/max` 块尾耗时、元素/文档数及进程 `VmHWM`。块尾耗时
只统计 `feed` 接收该块到该块产生的可定稿结论全部返回的区间，不包含文件读取时间。

## 输出契约

完整字段与语义见 `docs/contract.md`。核心规则：

- `element_text` 是子元素之前的字符数据；
- `tail_text` 是子元素结束后的尾随字符数据；
- 自闭合或空元素的 `text` 恒为空，其后的文字进入该元素 `tail_text`；
- CDATA 不展开实体，注释独立记账且不并入字符文本；
- 属性值中的字面 `<`、`>` 与实体不会被拆成多个属性；
- 所有区间为流内绝对左闭右开字节区间；
- 空元素、仅根元素文档和重复 `id` 都有显式字段，不静默合并。

每条拒绝记录包含文档序号、尝试路径、固定原因类别、停止区间和说明。文档审计记录
包含起止字节、状态、元素/拒绝计数、续接文档序号和首个可定稿元素路径。

四类固定拒绝原因：

- `attribute_quote_unclosed`
- `illegal_element_name`
- `illegal_text_character`
- `element_unclosed`

## 实现要点

- 分帧扫描器跨块保存标签、引号、注释、CDATA、处理指令和根深度状态；
- 完整文档缓冲上限随单份文档而非整个流增长，解析后立即释放；
- 文档内部按元素栈恢复，非法属性/名称/文本只拒绝所在元素，闭合标签不匹配只
  拒绝被悬挂的子树；
- 文档根未收束时在后续 XML 声明或根边界处恢复，流末仍悬挂的节点以
  `element_unclosed` 落入拒绝账目；
- 文本与属性在完整令牌上解码，UTF-8 补充平面字符和组合字符跨块不会被替换；
- `id` 重复检查按文档进行，所有参与节点都标记 `duplicate_id` 和从 1 开始的
  `id_occurrence`；
- 增量扫描与单文档解析均只使用有界临时缓冲，基准流不整体驻留内存。

## 目录

```text
include/gsb/        公共 API
src/                流式分帧、文档解析、生成器、JSON
tools/              CLI、独立整段 oracle、自动验收器
tests/              原生单元测试
docs/contract.md    字段与语义契约
scripts/            一键验收脚本
artifacts/          固定种子清单与验收报告
```
