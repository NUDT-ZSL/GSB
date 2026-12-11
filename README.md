# GSB 字形样本归约内核

这是一个面向手写字符训练集入库前核对的本地原生归约服务。它流式读取二进制字形样本文件，按样本自身字形标签累加频次，输出累计频次、字符类别分布、样本级拒绝定位和固定大小的时延/内存摘要。

核心约束：

- 每条样本恰好计入一次，只归属其自身 `label`；样本标识重复出现时仍按不同记录分别计数。
- `valid_points == 0` 的空点位样本拒绝，不并入任何标签。
- `label >= label_count` 的越界标签样本拒绝，不并入任何标签。
- `valid_points` 之后是尾部补齐区，补齐区必须全零；补齐点位对任何标签频次的贡献恒为 0。
- 同一批样本无论逐条、中等批、大批提交，还是交错重复提交，累计逐标签频次只由样本记录的重数决定。
- 批次预检、计数暂存和最终提交分离；结构损坏或批次内标签域不一致不会留下部分累计结果。

## 构建

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
ctest --test-dir build --output-on-failure
```

如果 `PATH` 中前置了失效的编译器包装脚本，CMake 会自动优先选择可执行的 `/usr/bin/g++`；显式传入 `-DCMAKE_CXX_COMPILER=...` 仍然优先。

产物：

- `build/gsb_reducer`：单次归约、stdin/stdout 常驻服务或 Unix socket 服务。
- `build/gsb_generate`：确定性二进制样本生成器。
- `build/gsb_selfcheck`：独立求值一致性、分片/交错、拒绝定位、资源与高频提交自检。

## 二进制格式

所有整数均为小端。文件头固定 64 字节：

| 偏移 | 字节 | 字段 |
|---:|---:|---|
| 0 | 4 | magic，固定 `GSB1` |
| 4 | 2 | version，当前为 1 |
| 6 | 2 | header_size，固定 64 |
| 8 | 1 | point_width，允许 1、2、4 |
| 9 | 1 | 保留，写 0 |
| 10 | 2 | flags，bit0 固定宽度标志必须为 1 |
| 12 | 4 | label_count，合法标签为 `0..label_count-1` |
| 16 | 8 | sample_count |
| 24 | 4 | points_per_sample |
| 28 | 4 | record_header_size，固定 24 |
| 32 | 8 | point_total，必须等于 `sample_count * points_per_sample` |
| 40 | 8 | payload_bytes，必须等于 `sample_count * (24 + points_per_sample * point_width)` |
| 48 | 16 | 保留，写 0 |

每条记录为 24 字节记录头加固定宽度点位区：

| 记录内偏移 | 字节 | 字段 |
|---:|---:|---|
| 0 | 8 | sample_id |
| 8 | 4 | label |
| 12 | 4 | valid_points，有效点位数 |
| 16 | 4 | 保留 |
| 20 | 4 | 保留 |
| 24 | `points_per_sample * point_width` | 点位编码，前 `valid_points` 个有效，其后为补齐 |

记录步长固定为 `24 + points_per_sample * point_width`。因此前后样本不会因补齐长度不同而错位。`valid_points` 之后、到 `points_per_sample` 之前的点位是补齐区；其中任一点位非零时，该样本以 `padding_nonzero` 拒绝，并在定位结果中给出首个非零补齐点的零基点位序号。

单点位、满点位、空点位和接近上限的补齐长度都由 `valid_points` 与时序数据表达，不需要改变记录步长。

## 生成样本

```bash
./build/gsb_generate \
  --output /tmp/gsb-base \
  --samples 600000 \
  --points 224 \
  --point-width 1 \
  --labels 256 \
  --shards 16
```

该命令生成约 `600000 * 224 = 134400000` 字节点位区，即约 128.2 MiB，并覆盖单点位、满点位、空点位、大补齐、重复样本标识、越界标签等形态。生成目录中的 `manifest.tsv` 给出逐样本来源与生成时状态，`expected.json` 给出生成口径的预期汇总。

## 单次归约

```bash
./build/gsb_reducer --batch /tmp/gsb-base/samples-*.gsb > result.json
```

输出包含：

- `batch`：本次提交的逐标签频次、接受/拒绝计数、拒绝原因、样本级诊断、耗时与 RSS。
- `snapshot`：常驻归约器累计的逐标签频次和字符类别分布。

`batch.ok` 表示批次本身被完整预检并处理；样本级拒绝时 `ok` 仍为 `true`，同时 `batch.status` 为 `partial`，拒绝明细在 `batch.diagnostics`。

只输出本次提交可加 `--no-snapshot`。`--pretty` 仅用于单次模式。

## 常驻服务协议

stdin/stdout：

```bash
./build/gsb_reducer --server
```

Unix domain socket：

```bash
./build/gsb_reducer --listen /tmp/gsb-reducer.sock
```

两种模式均使用一行一条命令、一行一条 JSON 回包。路径含空格时用双引号包围。

```text
SUBMIT FILE [FILE ...]
SNAPSHOT
SUMMARY
LOCATE SAMPLE_ID [LIMIT]
RESET
PING
QUIT
```

- `SUBMIT` 是一批原子提交：所有文件头先预检，样本级拒绝计入结果，但结构失败不会改变累计频次。
- `SNAPSHOT` 返回累计 `frequency` 与 `character_distribution`，两者均由同一组累计计数生成。
- `LOCATE` 查询最近一次成功批次中的样本记录，可返回同一 `sample_id` 的多个出现位置；`counted_label` 给出计入标签，`point_index` 给出首个有效点位或拒绝点位的零基序号。
- `SUMMARY` 返回按 `single/medium/large` 提交方式与 `small/base/extended` 负载档级划分的固定桶时延分布、p50/p95/p99/max、当前 RSS 与峰值 RSS。
- `RESET` 清空累计频次、定位索引和摘要。

示例：

```text
SUBMIT "/data/batch 001.gsb" /data/batch-002.gsb
SNAPSHOT
SUMMARY
LOCATE 52 16
QUIT
```

批次级诊断在 `SUBMIT` 回包中一次返回；常驻内存只保留最近一批的定位索引，不随成功提交次数增长。累计标签计数、固定数量拒绝原因计数和固定桶时延摘要均有上界。

## 判定与定位

拒绝状态：

- `label_out_of_range`：`label >= label_count`。
- `empty_points`：`valid_points == 0`。
- `invalid_point_length`：`valid_points > points_per_sample`。
- `padding_nonzero`：补齐区出现非零字节，`point_index` 指向首个非零补齐点位。

`SUBMIT` 回包的 `diagnostics.items` 同时给出文件索引、文件名、记录序号、样本标识、标签、有效点位数、原因和点位序号。最近批次的成功计入记录可用 `LOCATE` 查询。

## 资源行为

- 输入按 4 MiB 可复用缓冲区流式读取，不把整批文件映射或复制到常驻内存。
- 批次开始时预留一次定位索引；后续分片不会反复扩容搬移。
- 每批计数先暂存，完整成功后才并入累计索引。
- 摘要采用固定桶直方图，不保存逐次提交的完整时延历史。

当前机器实测（`Release`，600000 条，224 点位/条，256 标签）：

```text
base:     samples=600000  bytes=148801024  elapsed≈30-52 ms  peak RSS≈32 MiB
extended: samples=1800000 bytes=446402048  elapsed≈98-107 ms peak RSS≈70 MiB
stress:   2000 submissions, p95≈0.04-0.09 ms, max<1 ms, fresh-server RSS≈12 MiB
```

上述三组均与生成口径逐标签一致，`label_contributions_from_padding=0`。基准档同时满足 `<=256 MiB & <=12 s` 与 `<=512 MiB & <=6 s`；三倍档耗时低于基准的 4.5 倍且峰值低于 768 MiB。

## 自检

```bash
./build/gsb_selfcheck --quick
./build/gsb_selfcheck --bench --samples 600000 --points 224 --labels 256
```

`--quick` 使用独立逐样本求值器核对大、中、单条三种拆分，重复交错提交、重复样本标识、空点位、越界标签、非零补齐定位、截断文件原子失败和固定大小摘要。

`--bench` 生成基准与三倍样本，先预热文件页缓存，再对同批第二次归约计时；随后执行 2000 次小批提交并检查 p95、最大值、峰值 RSS 与定位索引是否保持批次上限。
