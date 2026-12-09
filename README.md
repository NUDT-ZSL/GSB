# GSB 汛期浮标观测接入内核

本工作区交付一个 C++20 增量接入内核，用于从连续字节流中恢复浮标观测文档边界、数值字段和传感器接口代际，并生成可核验的完成集合、挂起清单、裁决证据与吞吐摘要。

## 构建与测试

```bash
cmake -S . -B build-make -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++
cmake --build build-make -j 8
ctest --test-dir build-make --output-on-failure
```

生成的可执行文件为 `build-make/gsb`。

## 输入协议

每份文档是 UTF-8 字节流中的一个 `obsdoc` 元素：

```xml
<obsdoc buoy="B1" station="青岛海洋观测站" doc="B1-D1" seq="1">
  <sensor interface="WAVE-01" generation="1" seq="1"
          temp="12.5" wave="-2.5e-3" lat="36.024" lon="-7.25e-1"/>
</obsdoc>
```

支持以下衔接形态：

- 文档后可有一个或多个分隔字节；`gap_bytes` 记录该间隔。
- 相邻文档可首尾直接相接，无需换行。
- 空文档既可为 `<obsdoc ...></obsdoc>`，也可为自闭合 `<obsdoc .../>`。
- `sensor` 可直接携带数值属性，也可用 `<temp>...</temp>` 等子标签携带数值。
- `reset="1"` 表示显式新代际；无显式标记但 `generation` 改变时判为新代际；同代际则判为延续写入。

解析器不按块边界推断文档结束，而是完成标签词法和根元素收束后才提交文档，因此负号、小数点、指数符号、未闭合引号、半个标签和多字节汉字都不是结束信号。

## 命令

### 六类切分复现

```bash
bash scripts/reproduce.sh
```

等价命令：

```bash
build-make/gsb reproduce \
  --fixture-dir artifacts/reproduction/fixture \
  --out artifacts/reproduction/runs \
  --max-evidence 65536
```

输出目录逐档包含：

- `docs.tsv`：正常收束文档及起止字节区间、衔接形态、间隔字节数。
- `gen.tsv`：每个接口出现的代际与 `first` / `continuation` / `reset` 裁决。
- `values.tsv`：数值字段原文及 `valid` / `invalid` 状态。
- `pending.jsonl`：快照点未收束文档、已收区间、接口集合、挂起数值尾部及 `completed/started` 计数。
- `evidence.jsonl`：按文档序号和接口标识留存的边界/代际证据，受 `--max-evidence` 固定上限约束。
- `summary.json`：一致性、错误计数、吞吐、p99、最长块和峰值 RSS。
- `mismatches.txt`：与真值的逐项偏差；全量通过时为空。

### 生成独立语料

```bash
build-make/gsb generate \
  --out artifacts/generated/fixture \
  --seed 424242 --streams 4 --docs-per-stream 60 --plans
```

`--plans` 会同时重建 `whole`、`byte`、`half-tag`、`numeric`、`chinese`、`ultra` 六类块时序。

### 24 MiB 并发基准

```bash
bash scripts/benchmark.sh
```

该脚本生成三套固定种子输入：

- 12 路、约 24 MiB、51,840 份文档；
- 4 路、同一总量；
- 12 路、3 倍文档规模。

基准结果写入 `artifacts/benchmark-24m.json`，记录输入摘要、块种子、语义摘要、逐字节与极碎块吞吐、p99/最长块比、峰值 RSS、4/12 路一致性、并发吞吐变化和 3 倍规模比。
默认在摘要写出后清理大体积临时输入；设置 `KEEP_BENCH_FIXTURES=1` 可保留。

## 本工作区实测

参考语料共 4 路、160 份文档、623 条传感器裁决、2,477 个数值字段。六类切分与四次断链快照续接后的结果均为：

| 档位 | 完成文档 | 边界一致率 | 代际一致率 | 误延续 | 误重置 | 最终挂起 | 证据条数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| whole | 160/160 | 1.000 | 1.000 | 0 | 0 | 0 | 627 |
| byte | 160/160 | 1.000 | 1.000 | 0 | 0 | 0 | 627 |
| half-tag | 160/160 | 1.000 | 1.000 | 0 | 0 | 0 | 627 |
| numeric | 160/160 | 1.000 | 1.000 | 0 | 0 | 0 | 627 |
| chinese | 160/160 | 1.000 | 1.000 | 0 | 0 | 0 | 627 |
| ultra | 160/160 | 1.000 | 1.000 | 0 | 0 | 0 | 627 |

`numeric` 档位的三次快照分别把挂起尾部精确保留为 `-`、`0.`、`1.`，续接后 2,477 个数值全部完成且无错归。`byte`、`half-tag`、`numeric`、`chinese`、`ultra` 各记录 4 个挂起快照，`pending_invariant_failures=0`。

24 MiB 基准的当前摘要见 `artifacts/benchmark-24m.json`。核心门槛为：

- 极碎块吞吐不低于逐字节基线的 3.0 倍；
- 极碎块 p99 不超过基线 4 倍，最长块不超过基线 8 倍；
- 峰值 RSS 不超过输入字节数的 6 倍；
- 3 倍规模时 RSS 比和单文档耗时比不超过 4.5；
- 4 路与 12 路并行语义摘要一致率均为 1.000；
- 12 路吞吐不低于单线程基准的 60%。

## 内核结构

- `StreamParser`：单浮标增量状态机，只保留未闭合根标签、未闭合 `sensor`、未闭合数值字段和当前文档的小型裁决集合。
- `MultiplexIngest`：按浮标源维护独立状态，不把一个浮标源的半标签或挂起数值带入另一个源。
- `Sink`：完成文档、接口裁决、数值、挂起快照和诊断的最小回调面。
- 证据留档策略：达到固定上限后优先保留边界与代际重置证据、淘汰普通延续证据，并分别累计 `evidence_stored` 与 `evidence_dropped`，异常增加时明细不会无限增长。
- 基准执行器：逐字节与 1–24 字节突发块使用同一解析路径；4/12 路采用每源独立线程；3 倍规模在独立输入集上复测 RSS 和单文档耗时。

数值字段仅在闭合引号或匹配子标签结束后提交。快照时，字段的 `tail` 直接取已收原始字节，因此 `-`、`0.`、`1.`、`1.2e-` 等悬挂前缀不会被四舍五入、重新格式化或转移给相邻文档。
