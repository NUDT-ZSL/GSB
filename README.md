# 宇宙线强度训练对齐与可回查账目

本工程实现一条可在 Linux/WSL 上复现的宇宙线强度回归训练链路。目标不是只让最终
loss 接近，而是让多进程数据并行、微批次和梯度累积窗口下的**逐窗口计权账目**与
单进程全批训练采用同一口径，并使检查点参数在 `1e-5` 相对误差内对齐。

## 快速开始

工程已附带确定性探测记录：

- `data/detector_records.csv`：原始规模，16000 个规范时段。
- `data/detector_records_3x.csv`：约三倍规模，48000 个规范时段。

两套数据都含不等长掩码、整段无效曝光、单事件时段、重复回传和冲突回传。

```bash
# 单进程全批参考
python -m cosmic_ray reference \
  --input data/detector_records.csv \
  --output runs/reference \
  --accum-window 512 --micro-batch 8 --epochs 16 --hidden 256

# 四进程数据并行
python -m cosmic_ray distributed \
  --input data/detector_records.csv \
  --output runs/distributed \
  --accum-window 512 --micro-batch 8 --world-size 4 \
  --epochs 16 --hidden 256

# 比较窗口账目、检查点和不可采信清单
python -m cosmic_ray audit \
  --reference runs/reference \
  --candidate runs/distributed \
  --output runs/audit

# 回查一个时段
python -m cosmic_ray inspect \
  --ledger runs/distributed/segment_ledger.csv \
  --segment-id SEG-00001234
```

重新生成同类记录：

```bash
python -m cosmic_ray generate \
  --output data/detector_records.csv --unique-segments 16000 --seed 20261211
python -m cosmic_ray generate \
  --output data/detector_records_3x.csv --unique-segments 48000 --seed 20261211
```

## 计权与数据口径

对每个规范时段 `i`：

```text
mask_fraction_i      = mean(clip(mask_i, 0, 1))
effective_exposure_i = max(0, exposure_i) * mask_fraction_i
effective_events_i   = max(0, event_count_i) * mask_fraction_i
```

以下情况判为整段无效曝光，只进入“剔除账目”，不进入梯度：

- 事件计数、曝光或掩码无法解析，或包含非有限值；
- `exposure_i <= 0`；
- `mask_fraction_i == 0`；
- `effective_exposure_i` 数值为零。

单事件时段（`event_count == 1`）、显式重复回传、内容冲突回传和高比例遮挡不会被
静默删除。它们仍按上述口径计权一次，同时在不可采信清单中列出回查原因。只有
整段无效曝光不进入训练。

训练目标是带曝光偏移的分数 Poisson 负对数似然：

```text
eta_i = model(features_i) + log(effective_exposure_i)
loss  = sum(exp(eta_i) - effective_events_i * eta_i) / sum(effective_events_i)
```

因此缺测曝光多的时段不会因为补零或重复采样而被额外计权。

## 确定性去重与分窗

1. 按 `segment_id` 分组。内容签名由事件计数、曝光和掩码组成，不把回传标记当作
   物理内容；内容一致的多个回传只保留一个规范记录。
2. 内容冲突时不丢弃整组回传，而是确定性地选择质量最高的记录，并标记
   `duplicate_conflict`，供分析员回查。
3. 规范记录按自然 `segment_id` 排序后分成固定大小的累积窗口。窗口边界只取决于
   `accum_window` 和全局规范顺序，不取决于进程数、微批次、加载顺序或分片方式。
4. 最后一个不足整窗的尾窗仍分配记录并参与梯度；尾窗的有效事件计权同时写入窗口
   账目和总账。

`segment_id` 的重复记录无论在同一文件、同一窗口还是跨窗口出现，都先进入全局
规范集合，因此只会在一个窗口出现一次。实现不会跳过乱序到达的记录，也不会按
“重复标记”整批丢弃。

## 训练对齐语义

- **参考模式**：单进程，按微批次计算梯度，但跨所有窗口只累积、不更新；每个
  epoch 结束时才对整个批次执行一次优化器更新。因此它是微批次实现下的严格全批
  梯度参考。
- **并行模式**：每个 epoch 按全局规范索引对 `world_size` 取模分片。每个窗口内
  各进程只计算本分片的微批次梯度，并在本地跨窗口累计；epoch 末用 Gloo 做一次
  float64 `all_reduce`。逐窗口增量保留在 `local_grad_trace_rank_*.npz`，审计时
  可按分片重建逐窗口全局梯度，不会在前序累计梯度上重复归约。
- 所有窗口完成后统一执行一次 Adam 更新。这样进程数、微批次和窗口大小只改变
  计算划分，不改变数学目标，也避免小窗口带来的高频集合通信。
- 固定随机种子、float64 参数、确定性算子；默认每个业务进程单线程，避免线程数
  引起的非确定归约顺序。

## 输出账目

每次 `train`/`reference`/`distributed` 在输出目录写入：

| 文件 | 内容 |
| --- | --- |
| `accounting.json` | 逐窗口权威整批口径、分片观测汇总、总账和不变量 |
| `segment_ledger.csv` | 每个规范时段的计权、窗口、分片、内容哈希和原因 |
| `untrusted_segments.csv` | 所有需要关注的数据质量时段 |
| `retest_recommendations.csv` | 建议只补测该时段的清单 |
| `batch_decision.json` | 训练链路状态与数据缺口摘要 |
| `checkpoint.pt` | 模型参数、优化器状态和参数布局 |
| `reference_grad_trace.npz` | 单进程末轮逐窗口累计梯度轨迹 |
| `local_grad_trace_rank_*.npz` / `rank_*.json` | 各分片逐窗口梯度增量与进程峰值内存 |

`accounting.json` 的每个窗口至少包含：

```text
segment_count                    窗口消费的规范时段数
valid_segment_count              进入训练的时段数
invalid_exposure_removed         整段无效曝光剔除数
weighted_event_sum               有效事件计权之和
invalid_effective_exposure_seconds
duplicate_returns_suppressed     已去重回传条数
is_tail                          是否为尾窗
```

`segment_ledger.csv` 中每个 `segment_id` 可直接看到 `reason_codes`、
`counted_in_training`、`window_id`、`assigned_shard`、`weighted_once`、
`needs_retest` 和 `recommendation`。因此可以只补测一个时段，而无需整体重训。

`audit_runs` 会输出 `alignment.json`，其中：

- `window_accounting.differing_window_count` 必须为 0；
- `checkpoint.max_relative_difference` 必须不超过 `1e-5`；
- 若检查点失败，`first_parameter_exceeding` 给出参数名、展平索引、首个达到阈值的
  窗口和贡献最大的分片；
- `attribution` 区分 `training_chain` 与独立的数据缺口清单。

## 输入格式

支持 CSV/TSV、JSON、JSONL 和 NPZ。CSV 标准列名为：

```text
segment_id,event_count,exposure_seconds,mask,duplicate_flag
```

解析器也接受常见别名，如 `id`、`period_id`、`count`、`effective_exposure`、
`quality_mask`、`retransmit` 以及对应的中文列名。掩码可以是：

- 二进制字符串，如 `11010110`；
- 逗号/空格/分号分隔的数值；
- JSON 数组；
- 单个 `[0,1]` 比例值；
- NPZ 中每行一个数组或对象数组。

## 完整验收

```bash
python -m cosmic_ray acceptance \
  --input data/detector_records.csv \
  --three-x data/detector_records_3x.csv \
  --output artifacts/acceptance_full \
  --epochs 16 --hidden 256 --threads 1
```

验收覆盖 `world_size ∈ {2,4}`、`micro_batch ∈ {8,32}`、
`accum_window ∈ {512,2048}`，原始与三倍规模共 16 个并行配置，并重复最后一个
配置检查输出逐字段一致与耗时波动。默认不保留体积很大的逐运行目录；需要人工检查
时加 `--keep-runs`。报告位于：

- `artifacts/acceptance_full/acceptance_report.json`
- `artifacts/acceptance_full/acceptance_matrix.csv`
- `artifacts/acceptance_full/acceptance_summary.md`
- `artifacts/acceptance_full/audits/*/alignment.json`

判定界限：

- 窗口账目差异窗口数：`0`；
- 参数最大相对偏差：`1e-5`；
- 三倍规模并行耗时 / 单进程参考耗时：`<= 1.3`；
- 三倍规模业务进程峰值 RSS：`<= 640 MiB`；
- 三倍 / 原始峰值 RSS：`<= 2.5`；
- 同配置重复训练：参数、窗口账目、不可采信清单逐字段一致，耗时波动 `<= 15%`。

本仓库当前随附的验收结果（`artifacts/acceptance_full/acceptance_report.json`）
为：16/16 配置对齐、逐窗口差异数 0、
参数最大相对偏差 `7.27e-10`、三倍规模最大耗时比 `0.627`、三倍规模峰值 RSS
`467.5 MiB`、相对原始峰值 `1.38x`、重复运行耗时波动 `0.49%`。

## 测试

```bash
python -m pytest -q
```

测试覆盖内容一致的重复回传、冲突回传、整段无效曝光、单事件时段、尾窗、
参考/并行检查点对齐，以及人为改坏检查点后定位到具体窗口和分片。
