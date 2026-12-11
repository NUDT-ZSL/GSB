# GSB 射电频谱通道账目分析器

这是一个无外部依赖的 C++17 流式分析器，把接收机上送的 UTF-8 制表分隔采样块转换为下游窄带分析所需的逐块紧凑通道结果、需重发清单、逐频带累计统计和按观测批次的资源摘要。

## 构建与测试

```bash
make
./gsb selftest
make test
```

也可以使用 CMake：

```bash
cmake -S . -B build
cmake --build build
ctest --test-dir build --output-on-failure
```

`make test` 覆盖全掩码、空掩码、全零掩码、仅首通道、仅末通道、单通道、字段缺失、掩码长度不符、非法掩码字符、功率数量不符、非法功率、非法数值字段、CRLF、UTF-8 BOM、乱序、不同批大小，以及记录跨越任意文件字节边界的形态。

## 快速使用

```bash
# stdin -> stdout
cat corpus.tsv | ./gsb analyze > ledger.jsonl

# 多个文件按参数顺序拼成一条连续字节流；记录可以跨文件切断
./gsb analyze --batch-size 257 \
  --output ledger.jsonl \
  --resend-output resend.jsonl \
  --summary-output summary.jsonl \
  chunk-000.bin chunk-001.bin chunk-002.bin
```

主要选项：

| 选项 | 含义 |
|---|---|
| `-o, --output FILE` | 逐块 JSONL，默认 stdout |
| `--resend-output FILE` | 单独的需重发 JSONL；不指定时主输出中的 `status:"rejected"` 事件就是清单 |
| `--summary-output FILE` | 频带、批次和最终摘要；不指定时追加到主输出 |
| `--batch-size N` | 资源采样粒度提示，不改变记录切分、逐块结论或聚合结果 |
| `-q, --quiet` | 不向 stderr 打印运行摘要 |

输入也可以是 `-`。`record_start` 是拼接后输入流中的零基字节偏移，因此批内任意字节切分不会改变它；重新上送顺序会自然改变偏移，但稳定业务标识应使用记录中的 `arrival`。

## 输入记录

每条记录是 7 个 TSV 字段：

```text
batch<TAB>band<TAB>channel_total<TAB>mask<TAB>powers<TAB>arrival<TAB>range
```

- `mask` 只能是 `0`/`1`。空字符串是合法的零有效通道编码；全零位串也是合法的零有效通道块。
- 非空 `mask` 的长度必须严格等于 `channel_total`。
- `powers` 为逐通道整数序列，支持逗号或 ASCII 空白分隔，token 数必须等于 `channel_total`，其中不合格通道的功率也必须存在。
- 空掩码块即使 `channel_total > 0` 也仍需提供 `channel_total` 个功率 token；其紧凑结果长度为 0，有效计数为 0。
- 字段中的整数使用十进制；功率支持有符号 64 位整数，通道总数和到达序号必须为非负整数。

## 逐块结果

主输出是 JSON Lines。合法块的紧凑功率序列只由掩码决定，位置序号从零开始，并按升序逐项对应：

```json
{"kind":"block","batch":"OBS-1","band":"BAND-2","record_start":0,"record_no":1,"arrival":17,"range":"G0","status":"accepted","channel_total":5,"valid_count":3,"powers":[10,30,50],"indices":[0,2,4]}
```

拒绝块不输出 `powers`、`indices` 或部分紧凑序列：

```json
{"kind":"block","batch":"OBS-1","band":"BAND-2","record_start":91,"record_no":2,"arrival":18,"range":"G0","status":"rejected","channel_total":5,"reject_category":"MASK_LENGTH_MISMATCH","reject_field":"mask","reject_offset":40,"reject_detail":"mask length 4 != channel_total 5"}
```

拒绝类别是确定且互斥的单值：

| 类别 | 触发条件 |
|---|---|
| `MISSING_FIELD` | 字段不足，或必需的批次/频带/通道数/功率/序号/量程字段为空 |
| `EXTRA_FIELD` | 多于 7 个 TSV 字段 |
| `INVALID_FIELD` | `channel_total` 或 `arrival` 不是要求的十进制非负整数 |
| `INVALID_MASK_CHAR` | 掩码中出现非 `0`/`1` 字节 |
| `MASK_LENGTH_MISMATCH` | 非空掩码长度不等于 `channel_total` |
| `INVALID_POWER` | 功率 token 不是有符号整数 |
| `POWER_COUNT_MISMATCH` | 功率 token 数不等于 `channel_total` |

判定优先级依次为：字段数量、必需字段、通道数、到达序号、量程、掩码字符、掩码长度、功率。每条坏记录按这条固定顺序只产生一个类别，不会吞掉其后的合法记录。`reject_offset` 是记录内部零基字节偏移，和清单中的记录起始偏移、批次、频带一起可唯一定位重发对象。

## 聚合输出

摘要输出也是 JSON Lines，类型如下。

`kind:"resend"`：每条被拒记录一项，不合并、不丢类别：

```json
{"kind":"resend","batch":"OBS-1","band":"BAND-2","record_start":91,"record_no":2,"arrival":18,"reject_category":"MASK_LENGTH_MISMATCH","reject_field":"mask"}
```

`kind:"band"`：只累计合法块。`declared_channels` 是声明通道总数，`participating_valid_channels` 是掩码有效位累计数，`declared_index_span` 是该频带出现过的声明通道区间并集，`valid_index_span` 是实际有效原位序号的最小/最大边界。`power_occupancy` 基于紧凑功率序列，给出总和、最小、最大、均值及零/非零功率通道数。

`kind:"batch"`：按观测批次号累计送入块数、原始字节数、单块耗时 95 分位上界、最长耗时和业务进程峰值 RSS。重复且乱序出现的批次号会合入同一摘要。

`kind:"summary"`：全批次总块数、合法/拒绝块数、输入字节数、接受块声明通道数、有效通道数、耗时分布、峰值 RSS、外部墙钟吞吐和拒绝类别计数。

频带与批次摘要均按键排序；频带累计只使用加法、最小/最大等可交换运算，因此上送顺序、批大小和字节切分不会改变频带结论。耗时 95 分位来自固定大小的对数直方图，报告值是保守桶上界，不是对全部历史样本的无界保存。

## 资源与确定性设计

- 输入按 1 MiB 块读取并跨文件续接记录，不要求文件边界与记录边界对齐。
- 每块只在前向扫描中验证掩码、解析功率并直接生成紧凑数组；向量容量复用，不保留历史块或逐通道结果。
- 字节数和块数可随语料增长，但内存不由块数或通道总数驱动；只保留每批次固定大小的耗时直方图、每频带可交换统计和当前块工作区。
- 拒绝记录即时写出，重发清单不需要先缓存整批坏块。
- `record_no`、`record_start` 是本次输入流的定位信息；业务逐块字段（紧凑功率、原位序号、有效计数、拒绝类别、到达序号）不依赖批内位置或邻居。

## 基准语料与复现

内置生成器可创建确定性语料：

```bash
./gsb generate --out baseline.tsv --report baseline-generate.json \
  --blocks 24000 --target-mib 96 --min-channels 10000000 --seed 42

./gsb generate --out scale3.tsv --report scale3-generate.json \
  --blocks 72000 --target-mib 288 --min-channels 30000000 --seed 43
```

运行验收脚本会自动检查块数、字节数、通道数、空掩码与长度不符占比、吞吐区间对应的 p95 上限、最长耗时、RSS，以及 3x 的吞吐和 p95 相对变化：

```bash
make bench
```

结果写入 `build/bench/benchmark-result.json`，本次实测副本也保存在 `artifacts/benchmark-result.json`。在本机实测（语料写入本地盘，逐块输出到 `/dev/null`，仍执行完整解析、紧凑数组生成和 JSON 序列化）：

| 规模 | 块数 | 输入 | 声明通道 | 吞吐 | p95 | 最长 | 峰值 RSS |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1x | 24,000 | 107.1 MiB | 10.19M | 333 MiB/s | 0.016 ms | 0.233 ms | 17.3 MiB |
| 3x | 72,000 | 321.2 MiB | 30.57M | 347 MiB/s | 0.015 ms | 0.378 ms | 17.3 MiB |

实测吞吐高于 120 MiB/s，因此适用 25 ms 的 p95 上限；两种规模均远低于 15 ms，也低于 100 ms 最长耗时上限。实际磁盘输出同样会触发缓冲区落盘，验收时应以目标机器的结果为准。

## 文件

- `src/gsb.cpp`：解析器、聚合、JSONL 输出、生成器和内置自检。
- `tests/test_gsb.py`：边界形态、乱序、批大小和任意字节切分的集成测试。
- `tests/bench_gsb.py`：1x/3x 语料生成、指标提取和阈值检查。
