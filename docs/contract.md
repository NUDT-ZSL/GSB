# RootBatch 数据与输出契约（rootbatch-contract/1）

本内核不依赖网络与外部服务；工作区初始只有题面 `README.md` 与任务元数据，
因此仓库内置确定性生成器产出符合本契约的 `data/{edge,base,triple}/` 数据、
模型束与逐条参照。若评测注入同规格外部数据，`run` / `benchmark` 的
`--sequences`、`--bundle`、`--reference` 参数可直接指向这些文件。

## 1. 生长序列文件 `sequences.jsonl`

UTF-8 JSONL，每行一条**上报记录**；同一 `sequence_id` 出现多行即重复上报。
也接受 JSON 数组或 `{"sequences": [...]}`。每行字段：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `sequence_id` | string 非空 | 是 | 序列唯一标识（植株根系序列） |
| `box_id` | string 非空 | 是 | 观测框（rhizobox）编号，回询派单依据 |
| `observations` | array | 是 | 按观测先后排列的位置列表，可为 `[]` |
| `report_id` | string | 否 | 上报报文标识，缺省按行号生成 |
| `plant_id` | string | 否 | 植株标识 |
| `collected_at` / `received_at` | string | 否 | ISO8601 时间戳（仅审计/排序用） |
| `source` | string | 否 | 上报来源 |
| `generative_class` | string | 否 | 生成器真值，仅用于模型 sanity 统计 |

每个有效观测位置包含六个有限数值特征（顺序固定）：

`length_mm`（累计根长 mm）、`delta_mm`（区间增量 mm）、`angle_deg`（根轴与水平面夹角）、
`curvature`（曲率）、`depth_mm`（入土深度 mm）、`rate_mm_day`（生长速率 mm/day）。

也支持紧凑形式 `"features": [6 个数]`。无效位置显式写 `{"valid": false, "reason": "..."}`
（可无特征）；它计入原始观测但不进入有效位置、判别与计权。

契约错误一律带 `文件:行号` 与 `sequence_id`，CLI 以退出码 2 结束，不静默丢弃。

## 2. 模型束 `model_bundle.pt`

`torch.save` 的 `rootbatch-model-bundle/1` checkpoint，内含 float64 权重与配置：
标准化 `mean/std`、逐位置编码器 `enc_weight/enc_bias`、计权打分
`score_weight/score_bias`、类别层 `cls_weight/cls_bias`、零有效先验 `empty_logits`，
以及 4 个类别码 `ROOT_TYPE_DEEP_TAP / ROOT_TYPE_BRANCHED_FINE /
ROOT_TYPE_SHALLOW_SPREAD / ROOT_TYPE_DENSE_MAT`（深直根型、分枝细根型、
浅铺根型、密网根型）。仓库数据的模型由 `rootbatch.train_model` 固定种子训练得到。

## 3. 逐条独立前向参照 `reference/`

- `predictions.jsonl`：每个**唯一** `sequence_id` 一行：
  `class_code`（0..3）、`class_code_name`、`class_name`、`probabilities`（长度 4）、
  `confidence`、`valid_positions`、`weight_sum`。
- `position_weights.jsonl`：每个有效位置一行：
  `sequence_id, box_id, valid_position`（有效位置序号，从 0 起）、
  `obs_index`（在原始 observations 列表中的下标）、`score`、
  `position_weight`（计权中间量 `w=softplus(u)`）、`attention_weight`。
- `reference_meta.json`：计数与模型束 sha256。

`--reference` 也接受单个 `predictions.jsonl` 文件；加载器兼容
`label/pred_class/class`、`probs/probabilities/p` 等别名。缺省 `--reference` 时，
`run` 用内置 NumPy 逐条独立 oracle 现场比对。

## 4. 打包语义

- 预算 `--budget B` 的单位是**有效观测位置数**；普通窗口负载 = 窗内序列有效位置之和，
  硬上限 B。`--max-windows W`（默认 0=不限）为窗口数上限。
- 去重：同一 `sequence_id` 的首条上报为规范记录，其余进 `dedup_ledger.csv`
  （`CANONICAL` / `DUPLICATE_REPORT`）；框号冲突记 `box_conflict` 但归属仍取规范记录框。
- 打包默认 `canonical` 顺序：按 `(-valid_count, sequence_id)` 排序后首次适应；
  该策略与入场顺序无关，重排输入得到完全相同的窗口划分。`--input-order` 仅重排原始行。
- 序列原子归属：任何序列不跨窗拆分；`L>B` 的超长序列独占 `oversize` 窗口；
  零有效序列负载 0，放入首个可容纳窗口并使用零观测先验；单观测按 1 个有效位置计权。
- 窗口数上限导致无法放置的序列标记 `DEFERRED_REWINDOW`，进入
  `rewindow_manifest.csv` 与 `verdict.json.rewindow_manifest`，带原因码、中文原因、
  `box_id` 与建议动作；本内核默认配置（W=0）下当日批次全部序列入窗，不产生延后。

## 5. 判别与计权口径（Torch 窗口批算与 NumPy 逐条参照同公式）

```
xn     = ((raw - mean) / std) * mask          # 填充槽先写 pad_value，再被掩码清零
h      = ReLU(xn @ W_enc.T + b_enc)
u      = h @ w_score + b_score
w      = softplus(u) * mask                    # 逐有效位置计权中间量
alpha  = w / sum(w)                           # 仅在有效位置上归一化
z      = sum_t alpha_t h_t
logits = z @ W_cls.T + b_cls
p      = softmax(logits)
```

零有效序列直接使用 `empty_logits`。填充槽的 `pad_value` 只存在于物化缓冲区，
在进入编码器前被有效掩码乘零，且不计入 `w` 的和，因此类别/概率/窗口计权总数
对 `--pad-value` 取值完全不变（验收中 0 与 -17.31 两次运行逐字节一致）。

## 6. 输出文件（`--out` 目录）

| 文件 | 内容 |
| --- | --- |
| `sequence_predictions.csv` | 每唯一序列一行：类别、四类概率、置信度、有效位置数、计权和、窗口、归属状态、重复上报次数 |
| `position_weights.csv` | 每有效位置一行的 `score/position_weight/attention_weight`，带 `valid_position` 与 `obs_index` |
| `assignments.csv` | 唯一归属表：`sequence_id, box_id, window_id, order_in_window, valid_positions, assignment_status, reason_code, reason` |
| `dedup_ledger.csv` | 每条原始上报行的去重角色与重复组大小 |
| `window_accounting.csv` | 每窗口序列数、有效位置总数、填充槽数、内核/参照计权和、相对偏差、是否相等 |
| `dispositions.csv` | 每序列处置结论与原因（正常/单观测/零有效/超长独占/延后） |
| `rewindow_manifest.csv` | 需重新归窗序列：标识、观测框、原因、建议动作 |
| `requery_by_box.csv` | 按观测框汇总的回询/补采/重跑工单 |
| `alignment_diffs.csv` | 类别/概率/逐位置越界明细（含定位列）与高精度细节行 |
| `position_alignment.csv` | 全量逐有效位置计权对照：参照值/内核值/绝对/相对偏差/是否 ≤1e-3 |
| `alignment_report.json` | 全部指标、审计与闸门布尔值 |
| `verdict.json` | `ARCHIVE`/`REWINDOW` 两档裁决、计数、闸门、blockers、工单与不可定位条目 |

退出码：`0` 流水线完成（裁决可能是 `REWINDOW`）；`2` 契约/文件错误；
`3` 加 `--strict-gates` 且对齐闸门失败。

## 7. 验收阈值（`rootbatch.acceptance` 自动核算）

- 类别一致率 ≥ 0.995 且不一致 ≤ 3（edge/base/triple × 多预算 × 顺序/填充/窗口上限矩阵）；
- 逐序列概率相对偏差 ≤ 2%；逐位置计权相对偏差 ≤ 1e-3；窗口计权和相对偏差 ≤ 1e-3；
- 归属审计：重复/漏计/错框/双归属均为 0，归属行数 == 唯一标识数；
- 填充误计权位置/序列数为 0；
- 填充值 0 vs 非零固定值：不一致 0、所有中间量漂移 0；顺序重排窗口中间量漂移 ≤ 1e-5；
- base：打包+前向中位数耗时 / 逐条顺序中位数耗时 ≤ 2.2，峰值 RSS ≤ 384 MiB
  （让步档：RSS≤448 且耗时不劣化；或 ratio≤2.53 且 RSS≤320）；
- triple：同类质量闸不放宽，RSS ≤ 1.6× base RSS，ratio ≤ 2.6。

资源测量在独立子进程 `python -m rootbatch.cli benchmark` 中进行，
耗时为多轮块中位数，RSS 取 `ru_maxrss`。
