# GSB 地震波形归档与区间回取运行报告

- 运行目录：`/home/liang/feedback/uid42a8691e-default-1066/run/demo`
- 验收结论：**全部通过 ✅**
- 核对规模：顶层检查 7 项（失败 0），查询 11/11 通过，查询细项 118/118 通过

## 1. 装载校验

记录总数 11，有效 5，装载错误条目 8。

| 记录标识 | 字段路径 | 错误码 | 说明 |
| --- | --- | --- | --- |
| `REC-ERR-001` | `waveform_records.json:records[5].channel` | `missing_field` | 缺少必填字段 channel 或其值为空 |
| `REC-ERR-001` | `waveform_records.json:records[5].array_key` | `array_key_missing` | 波形 NPZ 中不存在数组键 'STA07__BHZ' |
| `REC-ERR-002` | `waveform_records.json:records[6].channel` | `channel_not_declared` | 台站 'STA01' 通道 'BXX' 未在 block_config.json 的 channels 中声明 |
| `REC-ERR-002` | `waveform_records.json:records[6].array_key` | `array_key_missing` | 波形 NPZ 中不存在数组键 'STA01__BXX' |
| `REC-ERR-003` | `waveform_records.json:records[7].sample_rate_hz` | `sample_rate_conflict` | 记录采样率 200 Hz 与块配置声明的 100 Hz 冲突（台站 STA01 / 通道 BHZ） |
| `REC-ERR-004` | `waveform_records.json:records[8].station` | `missing_field` | 缺少必填字段 station 或其值为空 |
| `REC-ERR-005` | `waveform_records.json:records[9].start_time` | `invalid_start_time` | 时刻缺少时区信息: '2026-01-01T00:00:00' |
| `REC-ERR-006` | `waveform_records.json:records[10].block_frames` | `missing_field` | 缺少必填字段 block_frames 或其值为空 |

## 2. 压缩块账目

- 块总数 27；原始采样字节 212320 （207.3 KiB）；编码载荷 130706 （127.6 KiB）
- 整体压缩比 `1.624x`，体积节省 38.44%；编码选择计数 {'delta': 25, 'bitpack': 2}

| 台站 | 通道 | 块数 | 原始字节 | 编码字节 | 压缩比 | 节省% | delta/bitpack |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| STA01 | BHZ | 5 | 72000 | 46220 | 1.558 | 35.81 | 3/2 |
| STA02 | BHZ | 6 | 41120 | 24368 | 1.687 | 40.74 | 6/0 |
| STA03 | BHZ | 4 | 24000 | 14992 | 1.601 | 37.53 | 4/0 |
| STA04 | BHZ | 8 | 59200 | 35134 | 1.685 | 40.65 | 8/0 |
| STA05 | BHZ | 4 | 16000 | 9992 | 1.601 | 37.55 | 4/0 |

逐块清单见 `reports/compression_report.json`，块文件见 `blocks/`。

## 3. 全量顺序解码基准

- 全量解码块数 27（正常 24 / 异常 3）；载荷总字节 130706；原始字节 212320；整体压缩比 `1.624x`。

## 4. 区间回取账目

| 查询 | 场景 | 序号窗 | 命中块 | 解码字节 | 有效/修复/缺口 | 可信度 | 相对全量节省% |
| --- | --- | --- | ---: | ---: | --- | --- | ---: |
| `q01_sta01_short_inside` | short_window | [1000,1600) | 1 | 9726 | 600/0/0 | trusted | 92.5589 |
| `q02_sta01_cross_boundary` | cross_block_boundary | [3800,4500) | 2 | 19452 | 700/0/0 | trusted | 85.1177 |
| `q03_sta01_boundary_aligned` | boundary_aligned | [4096,5096) | 1 | 9726 | 1000/0/0 | trusted | 92.5589 |
| `q04_sta01_multi_block` | multi_block | [3000,12000) | 3 | 30716 | 9000/0/0 | trusted | 76.4999 |
| `q05_sta02_overlap` | adjacent_overlap | [1900,2100) | 2 | 9496 | 200/0/0 | trusted | 92.7348 |
| `q06_sta03_corrupt_inner` | checksum_failure | [3200,4200) | 1 | 3748 | 0/0/1000 | degraded | 97.1325 |
| `q07_sta03_corrupt_edge` | checksum_failure_boundary | [4300,4700) | 2 | 7496 | 200/0/200 | degraded | 94.265 |
| `q08_sta04_repair` | corrupt_with_neighbor_repair | [3300,3500) | 2 | 9496 | 200/200/0 | repaired | 92.7348 |
| `q09_sta04_unrepaired_core` | corrupt_no_coverage | [2400,2800) | 1 | 4748 | 0/0/400 | degraded | 96.3674 |
| `q10_sta05_missing_inner` | missing_block_gap | [2200,2800) | 1 | 0 | 0/0/600 | degraded | 100.0 |
| `q11_sta05_gap_cross` | gap_with_valid_edges | [1800,3200) | 3 | 4996 | 400/0/1000 | degraded | 96.1777 |

- 每查询完整命中块/偏移/重叠裁决/缺口/修复来源见 `outputs/retrieval_<query_id>.json` 与 `outputs/fragments/<query_id>.npz`。
- 全部账目已写入 `ledger.sqlite3`（`query_runs / block_hits / provenance_intervals / adjudications / decode_account`）。

## 5. 验收明细（失败项）

所有顶层检查与逐查询细项均通过；三类人工构造场景（跨块边界、块校验失败、相邻块重叠）及修复/缺口分支核对一致。

