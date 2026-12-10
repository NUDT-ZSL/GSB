# wxarchive — 航空气象通报归档内核

面向 METAR/SPECI 交换流的文件后端归档内核。每条完整且可编码的到达形成不可变
`WXF1` 帧；`WIX1` 固定记录索引给出逐通报偏移与长度；修订归属叠加在帧之上，
不覆盖、不重排旧字节。塔台可按 `arrival_seq` 随机回读正文与数值字段。

题面未给出现成字节布局和样本，本工程因此定义了自包含的
[`wx-arrival/v1` 与 `WXF1/WIX1` 协议](docs/protocol.md)，并提供确定性语料
生成器、独立 Python oracle、C++ 内核测试和端到端验收。原始要求保存在
[`docs/task-spec.md`](docs/task-spec.md)。

## 一键验收

```bash
./scripts/run_acceptance.sh
```

脚本会完成 Release 构建、C++ 单元测试、生成边界/10 万/30 万条语料、运行独立
Python oracle 逐条对账，并把结果写到
`artifacts/runs/acceptance-report.json`。验收器检查：

- 每个归档字段与正文独立解析结果逐字段一致；
- 每帧偏移、长度、CRC、序号与参考编码一致，区间不交叠；
- 缺字段、单字段、重复修订、超长正文、待续和拒绝形态；
- 拒绝清单精确性、修订接受/替换/忽略归属；
- 吞吐 ≥45 条/秒、单条最坏耗时 ≤2 ms、峰值 RSS ≤256 MiB；
- 30 万条相对 10 万条的耗时 ≤3.2 倍、RSS ≤2.2 倍。

性能门限按连续 3 个独立进程轮次的中位数判定，报告同时保留每轮原始读数，避免
共享宿主的单次调度尖峰被误判为内核退化。

## 快速运行

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=/usr/bin/g++-15
cmake --build build -j"$(nproc)"

./build/wxarchive ingest \
  --input samples/arrivals.jsonl \
  --output artifacts/sample

./build/wxarchive read \
  --archive artifacts/sample.wxa \
  --arrival-index artifacts/sample.wxi \
  --arrival 2

./build/wxarchive export-offsets \
  --arrival-index artifacts/sample.wxi \
  --output artifacts/sample.offsets.jsonl
```

主要输出：

| 文件 | 作用 |
|---|---|
| `PREFIX.wxa` | 连续 `WXF1` 帧，正文按原字节保存 |
| `PREFIX.wxi` | 每条到达固定 80 字节定位表，权威偏移/长度来源 |
| `PREFIX.dispositions.jsonl` | 待续与拒绝项、原因、原文 token |
| `PREFIX.revisions.jsonl` | 每个 `message_id` 的修订归属与权威帧 |
| `PREFIX.summary.json` | 吞吐、p95/最坏追加耗时、峰值 RSS |
| `PREFIX.offsets.jsonl` | 可选紧凑定位表；用 `--offsets-jsonl` 或随时导出 |
| `PREFIX.wxf` | 可选帧序号加速索引；用 `--frame-index-file` 生成 |

默认不复制大段偏移/处置明细：偏移在 `WIX1` 中已是可直接定位的固定宽度表；
`export-offsets` 可在不改写归档的前提下导出 JSONL。`dispositions` 只记录异常；
正常归档字段从帧头或索引读取。

## 关键保证

- **正文同源**：时间、风、能见度与 QNH 全部在写入时从正文 token 重新解析。
  缺字段只清存在位，不写入猜测值。
- **边界不串报**：帧严格顺序追加，`offset + length` 即下一帧起点；回读不再做
  长度推断，超长正文也不会侵入相邻帧。
- **截断显式**：`complete=false` 记为 `pending_continuation`，不写残缺帧；
  同批后续通报照常归档。
- **拒绝精确**：越界、非标准、重复或单位冲突进入处置清单；不会夹带改写后的
  数值，也不会因一条异常中止批次。
- **修订可审计**：所有可编码到达保留不可变帧；权威修订由 `accepted_arrival_seq`
  指向，旧帧仍可按到达序号复核。缺失修订有明确接受或替代结论。
- **有界内存/临时文件**：追加只做解析、编码和有界队列入队，后台写线程顺序落
  归档与紧凑日志；修订排序使用有界外部排序。临时文件优先放在 `/dev/shm`，
  也可用 `--work-dir` 指定。
- **确定性**：同一输入顺序与构建产生相同帧、索引、偏移表与修订报告。

## 工程结构

```text
include/wxarchive/          公共内核接口、帧与索引类型
src/                        METAR 解析、帧编解码、流式归档、外部排序
tools/cli_main.cpp          ingest / read / export-offsets
tools/gen_corpus.py         确定性边界/规模语料
tools/oracle.py             独立 Python 真值与字节编码
tools/verify_acceptance.py  端到端一致性与资源验收
tests/test_core.cpp         无第三方依赖的 C++ 内核测试
scripts/run_acceptance.sh   一键构建与验收
samples/arrivals.jsonl      可直接运行的小样本
docs/protocol.md            输入、帧、索引、修订与资源口径
```

## 资源口径

`summary.elapsed_ns` 是整批墙钟；`max_append_ns` 是每次 `append()` 的线程 CPU
耗时，用于排除共享机器调度噪声，同时保留 `max_append_wall_ns`。内存取
`/proc/self/status` 的 `VmHWM`。验收默认关闭逐帧 `fsync` 以观测写入内核性能；
`durable_finalize=true` 时封批会对归档、索引和报告执行 `fsync`。

最近一次完整验收摘要留档在 `artifacts/acceptance-report.json`；重新运行脚本会
把新报告写到 `artifacts/runs/acceptance-report.json`。
