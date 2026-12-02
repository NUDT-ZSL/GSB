# 城市树木巡检共享卷：区间读取与校验恢复

本程序使用 Python 3 标准库，从本地 JSON 卷声明、块内容文件、区间请求清单和独立全量参考文件执行读取。它只物化与请求区间相交的数据块片段；相交块带损坏标记时，读取同条带的全部数据块与校验块做 XOR 奇偶恢复，再与全量参考逐字节核对，并写出可重新加载的 JSON 账目。

## 快速运行

```bash
python3 tools/generate_sample.py
python3 tree_volume.py read
python3 tree_volume.py replay
python3 -m unittest discover -s tests -v
```

`read` 默认读取 `samples/volume.json`、`samples/requests.json` 和 `samples/reference.bin`，账目写入 `accounts/read_ledger.json`。可用参数指定其他文件：

```bash
python3 tree_volume.py read \
  --volume samples/volume.json \
  --requests samples/requests.json \
  --reference samples/reference.bin \
  --ledger accounts/read_ledger.json
```

账目默认保存区间结果摘要；如需保存原始区间结果，可加 `--include-result-bytes`。

## 卷声明格式

```json
{
  "stripe_width": 256,
  "data_blocks_per_stripe": 4,
  "parity_blocks": 1,
  "data_length": 4096,
  "blocks": [
    {
      "id": "D0",
      "kind": "data",
      "stripe": 0,
      "index": 0,
      "length": 256,
      "content_file": "blocks/D0.bin",
      "corrupted": false
    },
    {
      "id": "P0",
      "kind": "parity",
      "stripe": 0,
      "index": 0,
      "length": 256,
      "content_file": "blocks/P0.bin",
      "corrupted": false
    }
  ]
}
```

- `stripe_width` 是每个固定数据块的字节宽度，必须为正整数并整除 `data_length`。
- `data_blocks_per_stripe` 是每条带的数据块数；`parity_blocks` 是每条带的校验块数，至少为 1。
- `blocks` 必须覆盖每条带的全部数据槽位和校验槽位，且 `id` 唯一。
- 块内容可由 `content_file`（相对声明文件解析）、`content_hex`、`content_base64`、`content_text` 或 `content` 提供，且只能选择一种。
- `length` 必须等于 `stripe_width`，也必须等于实际内容长度；`corrupted` 为布尔损坏标记。
- 最后一条带允许数据槽位不满，数据总长仍按 `data_length` 截止。

请求文件为 `{"requests": [{"id": "...", "offset": 0, "length": 100}]}`，也可直接使用 JSON 数组。`offset` 从 0 开始，区间为半开区间 `[offset, offset + length)`。

## 错误码

- `E_PARA`：字段类型、范围、缺失、长度不符、重复块或请求越界；输出中的 `field` 指出具体字段。
- `E_DECODE`：JSON 语法不可解析、内容文件不可读，或 hex/base64 内容无法解码。
- `E_RECOVER`：同一条带存在多个损坏数据块或校验块本身损坏，单 XOR 校验无法可靠恢复。

错误以 JSON 写入标准错误，进程退出码为 2。例如：

```json
{"status":"error","code":"E_PARA","field":"stripe_width","message":"stripe_width 3 must divide data_length 4096"}
```

## 样例覆盖

样例卷有 4 条带、每条带 4 个 256 字节数据块和 1 个校验块。`D5` 的内容被篡改并标为损坏，参考文件保留原始内容。请求覆盖：

- `R1-prefix`：起始偏移为 0，只命中 `D0` 的一部分。
- `R2-single-stripe`：单条带内跨 `D2`、`D3`。
- `R3-cross-stripe`：从条带 0 的 `D3` 跨到条带 1 的 `D4`、损坏块 `D5`。
- `R4-volume-end`：终止偏移触及数据总长，只命中 `D15` 的尾部。
- `R5-repeat-recovery`：再次命中 `D5`，用于汇总恢复次数。

每条映射记录包含 `block_id`、`stripe`、`slot`、块内 `block_start`/`block_end` 与请求内偏移。恢复依据包含条带号、所用校验块、全部参与块标识、恢复字节数与额外读取/物化字节数。账目中的 `comparison.mismatches` 逐项给出块标识、块内偏移及参考/读取两侧字节；无差异时 `passed` 为 `true` 且 `result` 为 `checks_passed`。

## 账目字段

- `requests[].mapping`、`requests[].boundary`：区间到块的映射与条带/首末块偏移换算。
- `requests[].decoded_block_count`、`requests[].result`：参与解码块数及结果摘要。
- `requests[].recovery`：恢复依据；未触发时为空。
- `requests[].comparison`：逐字节核对结果与差异清单。
- `requests[].bytes`：请求结果字节、恢复读取字节、恢复块字节、恢复代价增量与实际物化字节。
- `summary`：每条请求物化字节、全卷参考字节数、恢复额外开销合计，以及按块标识汇总的恢复次数。

物化字节定义为请求结果字节加上恢复时读取整条带及重建损坏块产生的额外字节；无恢复时等于请求区间长度。
