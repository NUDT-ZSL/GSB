# 城市废物收运区域归属判定内核（C++17）

`wasteassign` 是面向班次结束后批量签认的本地原生内核。它逐条读取称重事件，用精确整数几何判定服务片区归属，同时输出逐事件依据、边界裁决、区域/片区服务次数与净重账目，并提供可复验差异清单与调用级性能记录。

题面原文归档在 [`docs/TASK_PROMPT.md`](docs/TASK_PROMPT.md)，完整数据契约与裁决口径在 [`docs/SPEC.md`](docs/SPEC.md)。本机最终验收结果见 [`reports/acceptance.json`](reports/acceptance.json)、[`reports/acceptance.md`](reports/acceptance.md) 和 [`reports/diff-list.json`](reports/diff-list.json)。

## 当前实测结论

固定语料 `data/base`（32,000 事件、512 片区、8 区域）和 `data/boundary25`（边界事件 31%）均与独立 Python 参考逐事件零差异：

- 逐事件差异 `0`，证据缺失/孤立 `0/0`，汇总反算差异 `0`。
- 共享边、共享顶点、内洞边事件均唯一归属，`boundary_flag=true` 且候选清单可回查。
- 内洞内部事件明确标记 `inside_hole`，不计入洞主片区。
- 快速路径相对逐事件重算：核心吞吐 `32.53x`，外部整清单墙钟 `8.33x`；批次 P95/基线中位数 `0.040`。
- 峰值 RSS 为逐事件重算基线的 `1.027x`；事件扩至 4 倍时快速路径 RSS 比为 `0.981x`。
- 复用紧凑状态时峰值 RSS 为逐事件重算基线的 `1.487x`，仍低于 1.6 倍界限。
- 不同切分/乱序、几何变化、事件内容变化下，复用路径与全量重算差异均为 `0`。

数字随主机调度会波动，`tools/acceptance.py` 每次按同机实测重新裁决。

## 快速开始

```bash
# 构建 C++17 静态库与 CLI
./build.sh

# 快速契约测试：精确边界、空批/单事件/同点/三角/近满内洞、切分复用、确定性
python3 tests/test_contract.py

# 全量验收：8 个剖面、独立参考、25% 边界压力、性能、RSS、状态失效
python3 tools/acceptance.py

# 或在已构建后运行测试与全量验收
make verify
```

## 直接处理固定语料

```bash
# 全日清单连续处理
build/wasteassign process-manifest \
  --manifest data/base/manifest.json \
  --out-dir reports/kernel-base \
  --mode fast

# 与随包独立参考比较，输出差异清单
python3 tools/validate.py \
  --manifest data/base/manifest.json \
  --kernel reports/kernel-base \
  --reference data/base/reference \
  --out reports/diff-list-base.json \
  --mutation-selftest
```

`data/base/reference/` 是独立 Python 实现的结果，不是 C++ 内核导出。`data/boundary25/` 保持同一几何，仅把边界事件比例提高到 31%；可把上面的路径替换为 `data/boundary25` 复跑。

## CLI

```bash
build/wasteassign version
build/wasteassign geometry-info --geometry data/base/geometry.json

# 单批次
build/wasteassign process \
  --geometry data/base/geometry.json \
  --events data/base/batches/B00000.jsonl \
  --out /tmp/waste-one \
  --batch-id B00000 \
  --mode fast

# 全日清单；每批次耗时写入 batch_timings.jsonl
build/wasteassign process-manifest \
  --manifest data/base/manifest.json \
  --out-dir /tmp/waste-day \
  --mode fast \
  --timings /tmp/waste-day/timings.jsonl

# 复用上次状态；几何指纹变化会自动作废旧缓存
build/wasteassign process-manifest \
  --manifest data/base/manifest.json \
  --out-dir /tmp/waste-reuse \
  --state-in /tmp/waste-day/state.json \
  --state-out /tmp/waste-reuse/state.json

# 吞吐与批次调用耗时探针
build/wasteassign bench \
  --manifest data/base/manifest.json \
  --mode fast \
  --repeat 50 \
  --warmup 8 \
  --timings reports/bench/base-fast.jsonl

build/wasteassign bench \
  --manifest data/base/manifest.json \
  --mode naive \
  --repeat 8 \
  --warmup 2 \
  --timings reports/bench/base-naive.jsonl
```

`--mode fast` 使用网格候选索引；`--mode naive` 逐事件扫描全部片区，作为题面要求的重算基线。两种模式共用解析、事件累加、几何裁决和输出口径。

## 单个批次输出

`process` / `process-manifest` 的输出目录包含：

- `decisions.jsonl`：每事件唯一 `area_id`/`region_id`、依据类别、边界标记、候选片区、几何指纹。
- `evidence.jsonl`：与 `decisions.jsonl` 一一对应的依据记录，含 `decision_id` 与人类可读 `detail`。
- `region_summary.json`：按区域的服务次数/净重，并嵌套各片区账目。
- `area_summary.json`：按片区的服务次数/净重。
- `unassigned_summary.json`：`inside_hole`、`outside_all` 等未归属原因及重量。
- `batch_timings.jsonl`：批次调用耗时。
- `metrics.json`：事件总数、吞吐、峰值 RSS、状态命中等指标。

所有事件，包括未归属事件，都保留在逐事件输出与总量账目中；不会用丢弃事件或改写归属换取差异清单通过。

## 裁决语义

- 坐标是 `int64` 整数网格；交叉积、线段包含、绕数判定均为精确整数运算。
- 外环内部且所有内洞外部 -> `interior`。
- 落在任意片区外环边/顶点、内洞边/顶点 -> 收集全部候选，按 `area_id` 字典序取最小，`boundary_flag=true`。
- 落在内洞内部 -> `inside_hole`，不归属，不计入洞主片区。
- 落在所有片区之外 -> `outside_all`。
- 每个事件只有一个归属；边界事件另带 `boundary_kind`、`boundary_rule`、`boundary_candidates`，可解释“为什么是它”。
- 固定语料中的同一容器同一净重跨班次事件保持同一片区，不因批次顺序翻转。

## 状态复用与一致性

状态文件只缓存“几何指纹 + 点坐标 -> 纯归属结果”。区域边界改变时几何指纹变化，旧缓存整体作废；事件净重或事件号改变时，当前批次字段与汇总仍以当前输入为准。由此：

- 不同批次切分/提交顺序，逐事件归属与三份汇总逐字段一致；
- 几何变化后的复用路径与全量重算逐事件一致；
- 净重/点位变化后的复用路径与全量重算逐事件一致；
- 复用不会造成“汇总来自旧结果、明细来自新结果”的失配。

常规生产路径不启用缓存，按 JSONL 行流式处理，内存只保留几何、固定大小索引和汇总累加器。

## 代码结构

```text
include/waste_assign.h       C++ 公共 API：Geometry/Kernel/AssignmentCache
src/json.hpp               标准库最小 JSON 解析与转义
src/kernel.cpp             精确几何、网格索引、裁决、状态缓存
src/cli.cpp                流式批处理、汇总、清单、基准与指标
build/libwasteassign.a     可链接静态库
build/wasteassign          命令行进程
tools/generate_corpus.py   固定种子语料与边界夹具生成器
tools/reference.py         不链接 C++ 的独立 Python 参考
tools/validate.py          逐事件/证据/汇总差异清单
tools/acceptance.py        全量验收与性能/RSS 裁决
tests/test_contract.py     快速契约测试
data/base                  32,000 事件基准语料 + 独立参考
data/boundary25            31% 边界事件压力语料 + 独立参考
reports/                   验收、差异清单、调用级耗时
```

仅依赖 C++17 编译器、Make 与 Python 3 标准库；无第三方 C/C++ 库、无网络或外部服务。

## 环境

本机验证环境：Ubuntu 26.04 / WSL2，`g++ 15.2.0`，Python 3.14。`build.sh` 会优先尝试 `$CXX`，再尝试 `/usr/bin/g++`、`/usr/bin/c++`，可绕开 PATH 中失效的编译器包装脚本。
