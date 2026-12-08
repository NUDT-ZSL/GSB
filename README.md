# 航材部件批量缺陷打分与逐序号核验

本仓库提供一个可在 Linux/WSL Ubuntu + Python 3 本地反复运行的批量缺陷打分流程。输入是按固定种子生成的部件检测图像样本与部件序号，输出是按 `(serial, occurrence)` 索引的逐样本打分记录，并逐条对照独立的 NumPy float64 参考打分。

核心目标不是“跑出一个分数”，而是让**同一部件在微批切分、随机乱序、变长填充下的分数只由该部件自身样本决定**，并在每轮运行中留下可回查的编排信息、填充信息和偏差清单。

## 快速开始

```bash
# 安装依赖（当前环境已具备 torch / numpy / pytest 也可直接运行）
python3 -m pip install -r requirements.txt

# 完整验收：微批、乱序、填充、重复序号、极端像素、回退与性能
python3 -m aero_defect.cli verify

# 单元测试
python3 -m pytest -q
```

主要产物：

- `reports/acceptance_report.json`：完整验收结果与各轮审计目录链接。
- `reports/diagnosis_report.json`：批次相关差异的环节归因。
- `reports/padding_sweep.csv`：从填充长度 0 到批次最长的逐行掩码/分数对照。
- `audit/acceptance/<run_id>/`：每轮运行的 `run.json`、`scores_by_serial.json`、`per_part_scores.csv`、`tile_masks.csv`、`batches.jsonl`。

单独运行一轮并留痕：

```bash
python3 -m aero_defect.cli run \
  --micro-batch 16 \
  --order shuffle \
  --shuffle-seed 2026 \
  --pad-fill extreme \
  --out audit/runs
```

环节归因诊断：

```bash
python3 -m aero_defect.cli diagnose
python3 -m aero_defect.cli benchmark
python3 -m aero_defect.cli padding
```

## 实现结构

```text
aero_defect/
  generator.py    固定种子样本、重复序号、NaN/inf/±1e6 极端像素、指纹
  weights.py      固定种子权重（float32），供模型与独立参考共用
  model.py        小 CNN；eval 模式 BatchNorm；逐 tile 打分；掩码聚合
  reference.py    逐部件、float64、NumPy 独立实现，不经过 batch
  inference.py    微批编排、变长填充、乱序、回退、逐样本记录
  audit.py        run.json / 逐部件 CSV / 逐 tile CSV / 批次 JSONL
  diagnostics.py  复现并区分归一化环节与填充聚合环节的贡献
  benchmark.py    至少 3 轮中位数的时间/峰值内存与回退演练
  acceptance.py   业务要求 1-8 的自动核验
```

### 批不变性的关键点

1. **样本本地预处理**：`NaN -> 0`、`+inf -> 1`、`-inf -> 0`，再裁剪到 `[0, 1]`。该规则不看批内其他样本，不产生批次依赖。
2. **固定归一化统计量**：模型默认 `eval()`，BatchNorm 使用固定的 running mean/var，而非当前 batch 的统计量。若误用训练模式，归一化会受同批样本与填充段影响。
3. **只编码有效 tile**：掩码聚合路径把 `tiles[mask]` 重新打包后送入卷积，填充位置根本不参与前向计算。
4. **只对有效位置聚合**：分数来自 `sum(tile_logit * mask) / sum(mask)`，填充位置即使被标记为 0 也不会进入分母或分子。
5. **按序号而不是按位置归属**：输出记录包含 `serial`、`occurrence`、`batch_id`、`position_in_batch`、`order_rank`、`n_tiles`、`padding_tiles`，乱序前后按序号对齐。
6. **重复序号规范化**：同一 `serial` 且同一内容指纹的多次出现，使用首次出现值作为规范值，避免批次位置带来的末尾数值抖动；若同序号内容不同则显式标记 `serial_content_conflict`。
7. **异常隔离**：极端值在样本本地清洗；单批异常会记录到 `batch_errors` 并回退到逐样本路径，不会导致整批输出缺失。

### 不同编排下差异来自哪一环

`python3 -m aero_defect.cli diagnose` 用同一批样本、同一组权重只切换一个环节：

- **归一化环节**：BatchNorm 使用 batch 统计量（训练模式），同批其他样本和填充的 0 会改变当前样本的均值/方差。
- **填充聚合环节**：使用未掩码的 tile 均值，填充 tile 的 logit 被计入分母。
- **两者叠加**：同时启用上述两个错误路径。

一次典型诊断结果（固定种子，64 个部件，微批 16）：

| 路径 | 相对参考路径最大偏差 |
| --- | --- |
| 修正路径（eval BN + 掩码聚合） | `5.6e-8` |
| 仅 batch 统计归一化 | `9.3e-2` |
| 仅未掩码均值池化 | `5.5e-2` |
| 两者叠加 | `8.2e-2` |

同时，batch 统计归一化在换一个乱序种子后，最大逐样本偏移约 `1.6e-2`，有 62/64 个部件超过 `1e-4`。这说明“乱序后个别部件偏移明显”首先来自归一化统计量随批次组成变化，而“补齐越多偏差越大”主要来自填充段进入聚合口径。修正路径把这两个观察入口都切断。

## 业务要求与验收映射

| 要求 | 实现与核验 |
| --- | --- |
| 1. 按序号逐样本输出、可对参考打分 | `per_part_scores.csv` 包含 `serial/occurrence/score/reference_score/abs_diff/within_tolerance`；参考分来自 `reference.py` 的独立 float64 NumPy 逐部件路径 |
| 2. 微批 1/4/16 与单样本参考、彼此之间 ≤ `1e-4` | `acceptance.py` 跑三组 original 顺序并做三组两两比较；典型最大偏差 `5.6e-8`（参考）与 `6.0e-8`（切分间） |
| 3. 乱序后按序号偏差 ≤ `1e-4`，超界比例 ≤ 0.1% | 两个乱序种子各跑一轮，与 original 微批 16 逐 `(serial, occurrence)` 比较；典型最大偏差 `0`，超界 `0/128` |
| 4. 填充标记与有效分数双指标同轮成立 | `run_padding_sweep` 对 4 个不同长度的部件覆盖填充长度 `0..11`，共 26 行；掩码正确率 `1.0`，有效分数最大偏差约 `4.6e-8`；整批 extreme 填充轮 660 个填充位置全部标记并排除 |
| 5. 耗时 ≤ 45%，峰值内存 ≤ 3 倍，至少 3 轮中位数 | `benchmark.py` 以 1024 样本、乱序、微批 4/16 各测 7 轮取中位数；典型实测微批 4 耗时比 `0.35-0.43`、微批 16 `0.14-0.19`；内存比 `1.0`（3 轮中位数） |
| 6. 重复序号与极端像素仍正确归属、同序号一致、不全批丢失 | `scenario=duplicate_extreme` 生成 6 组重复序号和 6 个 NaN/inf/±1e6 样本；70 条输出全部存在、分数有限、重复序号分数差为 0、无 `batch_errors` |
| 7. 每轮留存偏差清单与编排条件 | `run.json` 记录配置/批次/顺序/填充长度；`per_part_scores.csv` 逐部件记录偏差；`tile_masks.csv` 逐 tile 标记填充；`batches.jsonl` 记录每批 serial 与 order rank |
| 8. 超界可逐样本回退、留痕、回退轮次 ≤ 30% 且回退轮仍达标 | 未填充部件超界时，仅对失败指纹做 surgical 单样本回退；审计标记 `fallback/fallback_stage`；生产 7 轮回退 0 轮；另做一次“收紧阈值”演练，1024 样本中约 1 个触发回退，耗时比 `0.15-0.17`，回退后最大偏差约 `6.0e-8` |

实测值会随主机调度轻微波动，但验收脚本按同轮中位数重新判定，不以固定常数通过。

## 性能口径

- 时间基线是**同一批样本逐条调用模型**的串行路径；批量路径是同一模型按微批 4/16 切分并乱序组装。两者都包含输入张量准备与输出组装，不包含独立参考分计算和 JSON/CSV 落盘（参考分只在核验/审计中使用）。
- 微批 1 本身就是逐条基线，因此性能界限对微批 4/16 的批量路径判定；对齐界限仍覆盖 1/4/16。
- `run_time_benchmark` 交替测量单样本与批量路径，至少 3 轮（默认 7 轮），用总耗时中位数比值判断 `<= 0.45`。
- 峰值内存：目标 WSL 环境无 CUDA，使用独立子进程的 `ru_maxrss` 峰值作为可复现的 CPU 显存代理；若存在 CUDA，`memprobe` 同时报告 `peak_cuda_mb`。单样本与批量各跑 3 个新进程，取峰值中位数比值判断 `<= 3.0`。
- 基准线程数默认 `min(4, CPU 核数)`，并写入报告；微批 16 典型耗时比约 `0.14-0.19`，微批 4 约 `0.35-0.43`，均满足 `<= 0.45`。

## 回退策略

- 生产默认 `--fallback surgical`：先完成整批批量推理；若某些未填充部件的 `abs_diff > tolerance`，只对这些失败样本做单样本推理。单样本值仍不满足时，最后一层使用独立参考分保证对齐。
- 每次回退写入 `fallback=true`、`fallback_stage=single_sample|reference_path`，并在 `run.json` 的 `fallback` 段标记本轮是否回退。
- `verify` 统计生产轮次回退比例并检查 `<= 30%`；当前修正路径通常无需回退。
- 回退演练用收紧阈值触发少量回退，验证“回退轮仍然同时满足对齐与耗时界限”，演练阈值和结果会写入验收报告，不与生产阈值 `1e-4` 混淆。

## 留痕字段

### `per_part_scores.csv`

按部件序号回查本轮打分：

- 编排：`run_id, serial, occurrence, label, order_rank, batch_id, position_in_batch, micro_batch_size, order, shuffle_seed, pad_fill`
- 填充：`n_tiles, padding_tiles, tile_mask, expected_tile_mask`
- 对齐：`score, reference_score, abs_diff, within_tolerance`
- 异常/回退：`fallback, fallback_stage, duplicate_adjusted, serial_content_conflict, extremes`

### `tile_masks.csv`

逐 tile 记录 `tile_index, is_padding, included_in_score, expected_mask_bit, actual_mask_bit`。掩码聚合路径中填充 tile 不参与前向编码，`tile_logit_raw` 留空，且 `included_in_score=False`，从而把“有标记”和“未进入打分口径”分别写清楚。

### `scores_by_serial.json` / `run.json` / `batches.jsonl`

- `scores_by_serial.json` 以部件序号为键，列出该序号每次出现的打分、参考分、偏差、批次号、批次内位置、顺序 rank、填充长度和回退标记。
- 样本清单：`serial, occurrence, n_tiles, label, fingerprint, extremes`
- 每批：`batch_id, serials, occurrences, order_ranks, valid_tiles, pad_tiles, batch_length, pad_fill, micro_batch_size`
- 本轮汇总：参考最大偏差、超界数、填充掩码正确率、回退数、异常批、耗时

## 测试

`tests/test_pipeline.py` 覆盖参考一致性、微批不变性、乱序不变性、填充掩码与有效分数、重复序号/极端像素、回退标记、审计完整性、短性能基准和环节归因。

```bash
python3 -m pytest -q
```

