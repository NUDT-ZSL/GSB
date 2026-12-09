# 湿地瓦片记录语料说明

本目录由 `tools/build_corpus.py` 确定性生成，种子为 `20261210`。所有块均使用仓库内定义的 `wetland-tile-block-v1` 小端格式；`tools/reference_check.py` 不调用校验内核，独立解析同一批文件并生成参考结论。

## 格式口径

- 块头固定字段 64 字节，`header_len` 给出包含可选填充的完整块头长度，条目区从 `header_len` 开始。
- 每个变长条目为 `u32le length` + `length` 字节负载，合法 `length` 范围为 1..65536。
- 块尾为 `u32le CRC32-IEEE`，校验范围是块尾前的全部块头与条目字节。
- 零基 `error_offset` 表示首个被拒绝或缺失的结构位置；截断时等于观测到的文件长度。
- `error_record_index` 从 1 开始；块头或块尾级问题使用 0，完好块为 `null`。

## 主验收批次

- 清单：`corpus/manifests/main-sorted.jsonl`，块数：384。
- 巡检周期：C2026W47, C2026W48, C2026W49。
- 块规模范围：2518..8367620 字节。
- 单块条目数范围：1..4096。
- 单条长度范围：1..65536 字节；宽幅语料覆盖 1 到 65536，极差超过两个数量级。
- 场景计数：{"entry_length_out_of_range": 40, "tail_checksum_mismatch": 48, "truncated": 40, "valid": 256}。
- 顺序与切分：`main-shuffled.jsonl`、`main-reversed.jsonl`、`split-96-*.jsonl`、`split-half-0.jsonl`、`split-half-1.jsonl` 均指向同一组块文件。

## 边界与内存扩展

- 边界清单：`corpus/manifests/boundary.jsonl`，21 个用例，覆盖空文件、单记录、等长记录、十倍/超大变长、各类截断、坏校验、长度越界和不适配块头。
- 内存 128 块清单：`corpus/manifests/memory-128.jsonl`。
- 内存 512 块清单：`corpus/manifests/memory-512.jsonl`。
- 两份内存清单共享一个恰好 8388608 字节（8 MiB）的最大块，并分别包含 127/511 个小块。

## 复现

```bash
python3 tools/build_corpus.py --root . --seed 20261210
python3 tools/reference_check.py --manifest corpus/manifests/main-sorted.jsonl --output corpus/reference/main-sorted.jsonl
./scripts/run_acceptance.sh
```
