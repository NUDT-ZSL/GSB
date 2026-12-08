# 朗读片段混合精度训练 — 可独立运行的裁决组件

本目录交付一套**自包含、可复跑、带独立验收裁决**的组件 `adjudicator`，用于回答值班复核的核心问题：
在微批次 `B∈{1,2,4}`、累积窗口 `W∈{2,4}`、乱序到达/片内打乱、高补齐比例、float16 缩放与溢出跳步等条件下，
**哪些逐样本分数可以发布、哪些窗口更新实际未生效、梯度与更新次数是否与全精度逐片回放吻合、账目与资源开销是否可信**。

所有数据与真值均由本工作区的固定种子生成规则从零产出（`adjudicator/data_gen.py`），不依赖外部数据集、预训练权重或网络。

## 一键运行

```bash
# 环境：Python 3.14 + torch 2.15 CPU + numpy 2.5（当前镜像已预装；缺失时执行）
bash scripts/setup_env.sh

# 完整验收：生成数据/真值 → 6 类场景 + 两次独立确定性运行 → 独立裁决 R1..R8
python3 run_acceptance.py        # 或 bash run.sh
```

退出码 `0` 表示 R1..R8 全部通过；验收不变量失败返回 `5`；输入契约问题返回可区分业务码
（片段集缺失 `2` / 格式不合规 `3` / 种子越界 `4`）。最近一次完整运行结果：**`overall_pass=true`，退出码 0**，
机器可读结论见 `reports/acceptance_summary.json`，人读报告见 `reports/acceptance_report.md`。
时序指标随机器负载小幅波动（多次完整运行 R4 为 4.3–5.6s、峰值 RSS 约 363MB、R3/R5 倍率在 0.8–1.1），
均远优于阈值；评分差、梯度偏差、窗口/跳步集合、更新次数与确定性字段跨运行逐值相同。

快速单测：

```bash
python3 -m pytest tests/ -q     # 8 项不变量测试，约 2 秒
python3 -m adjudicator.cli verify          # 仅对已有证据重新裁决
python3 -m adjudicator.cli error-selftest  # 业务码契约自检
```

## 命令行

| 命令 | 作用 |
| --- | --- |
| `python -m adjudicator.cli generate --seed 20261209` | 生成 `data/clips.jsonl`（3000）、`stress_clips.jsonl`（384）、`arrival_snapshot.json`、`generation_manifest.json` 与 `data/truth/` 全精度真值 |
| `python -m adjudicator.cli scenario matrix` | B×W 六配置全量对照（产物 `reports/runs/matrix/`） |
| `... scenario coverage` | 1:1..1:8、补齐 0%..70% 网格 + W=3/5 尾批 + 补齐耗时倍率 |
| `... scenario injection` | 注入近 fp16 上限梯度（每片梯度坐标标定到 60000≈65504 的 91.6%），验证溢出/跳步/恢复 |
| `... scenario perf` | 3000 片段 B4/W4 连续训练，测量端到端耗时与进程峰值 RSS |
| `... scenario arrival` | 乱序到达 + 窗口内归约次序对照 + 重复耗时基准 |
| `... scenario steps` | 片内步序打乱方案的归属审计 |
| `... scenario det --out reports/runs/det_run1` | 确定性完整流程（编排器以两个独立进程各跑一次） |
| `python -m adjudicator.cli window --ledger reports/runs/injection/ledger.jsonl --no 7` | 回看某窗口全部账目 |
| `python -m adjudicator.cli window --ledger reports/runs/perf/ledger.jsonl --class C03 --data data` | 按班级过滤涉及的窗口，复现异常时刻账目 |

## 组件结构

| 模块 | 职责 |
| --- | --- |
| `adjudicator/config.py` | 固定种子、阈值（1e-4/5%/240s/1200MB/1.35/1.5）、覆盖网格与班级画像 |
| `adjudicator/data_gen.py` | 固定种子片段集、到达快照（含规范序与乱序置换）、内容/目标生成规则 |
| `adjudicator/dataset.py` | 严格 schema 校验、业务码、批构造、步归属清单 |
| `adjudicator/model.py` | 小型序列评分模型（步投影 + 掩码循环 + 掩码均值池化 + 评分头，fp32 主参数） |
| `adjudicator/reference.py` | 单进程全精度逐片回放：逐样本评分真值、手工逐项加权梯度、B4/W4 逐窗口梯度矩阵与更新次数 |
| `adjudicator/scaler.py` | fp16 损失缩放/溢出闸门：真实 `float16` 转换探针、backoff/grow 状态机 |
| `adjudicator/engine.py` | 微批次+累积引擎：窗口加权归一化、缩放反算、更新/跳过、逐窗口账目、归属审计、尖峰标定、双评分路径 |
| `adjudicator/scenarios.py` | 七个验收场景与耗时基准 |
| `adjudicator/verify.py` | 独立重读全部证据并裁决 R1..R8，产出 JSON/MD/CSV |
| `adjudicator/error_contract.py` | 缺失/格式/种子三类业务码的可执行自检 |
| `adjudicator/orchestrator.py` + `run_acceptance.py` | 子进程隔离编排（每个场景独立进程，det 双进程） |
| `tests/test_adjudicator.py` | 评分不变、梯度一致、溢出恢复、尾批、归属、确定性、业务码 |

## 关键裁决口径（设计说明）

- **评分发布口径与训练配置解耦**：可发布分数由固定种子的 fp32 规范评分模型对每条片段逐片计算（与全精度回放同一条代码原语），
  再用各配置自己的微批次填充/掩码归约做一次 batched 评分交叉验证。因此 B/W 变化不可能改变同一片段分数；
  六配置下与真值的评分不一致片段数均为 **0**（实测最大绝对差 `0.0`，逐字段相同）。
- **梯度一致性口径**：窗口目标为 `L = Σ w_i (s_i-y_i)² / Σ w_i`；微批次损失除以**整个窗口**权重和后反传，
  故微批次切分与窗口内归约次序只改变浮点求和顺序。每个窗口同时用独立的逐片 `torch.autograd.grad`
  手工逐项累加作为基准，窗口末梯度相对偏差阈值 `1e-4`；全量六配置实测最大值 `8.7e-6`。
- **float16 混合精度与溢出账目**：CPU 上直接 `autocast(fp16)` 计算会给本模型带来约 `6e-4` 的梯度偏差（超过裁决阈值），
  因此受裁决的梯度链保持 fp32 主参数与 fp32 累加（与全精度口径吻合）；float16 用于**损失缩放后的梯度表征闸门**——
  对 `S·g` 做真实 `torch.float16` 转换，越界/非有限即判溢出，按 AMP GradScaler 语义 `scale×0.5` 并跳过该窗口优化器更新，
  连续干净窗口后 `scale×2` 恢复。每个窗口记录 `scale_used/scale_after`、溢出原因与探针极值、`update_count`。
  该口径精确复现了事故中“溢出跳步但计数照常推进”的对账问题，并保证跳步窗口绝不计入更新次数。
- **补齐步正确处理**：补齐步为全零掩码位，只计数与归属审计，不进入循环/池化，故高补齐比例既不稀释分数也不显著增加耗时
  （高补齐组实际步账目约为直线组 4 倍，完成时间倍率实测 `0.91`，限 `1.35`）。
- **确定性**：CLI 统一单线程 CPU、固定种子与确定性算子；两次独立子进程运行的评分、梯度偏差清单、缩放序列、
  跳步集合、更新次数逐字段相同（差异数 0），连不含计时字段的逐窗口账本也完全一致。

## 最近一次验收关键结果（固定种子 20261209）

| 需求 | 结果 | 实测 |
| --- | --- | --- |
| R1 六配置（B=1/2/4 × W=2/4，各 3000 片） | 通过 | 评分不一致 0；梯度最大相对偏差 8.71e-6 ≤ 1e-4；班级排序翻转 0；两类条件同配置同时成立 |
| R2 缩放/溢出账目 | 通过 | 注入窗口 #7/#24 溢出并跳过（2/48=4.17%≤5%）；账目归属不一致 0；下一窗口即恢复；缩放退避后回升；注入场景梯度偏差 1.55e-6 |
| R3 补齐网格/尾批/耗时 | 通过 | 14 个组合标签全覆盖（1:1..1:8、0%..70%）；评分差异 0；步账目不一致 0；W=3/5 尾批声明=实测（各配置尾批=1）；耗时比 0.82≤1.35 |
| R4 3000 片 B4/W4 | 通过 | 端到端 5.62s ≤ 240s；峰值 RSS 363.1MB ≤ 1200MB；更新 188=真值 188；窗口梯度范数对齐偏差 2.3e-6 |
| R5 两种输入方案 | 通过 | 乱序到达/片内打乱归属错配 0；乱序/顺序耗时比 0.99（重复中位数）≤1.5；归约次序调整后评分完全相同、梯度清单差 ≤1.5e-6 |
| R6 两次独立运行 | 通过 | 五大字段差异 0；账本（除计时）差异 0 |
| R7 数据与真值 | 通过 | 3000 主片段 + 384 压力片段；每片含 id/学员/班级/E/P/权重/到达位置；真值评分 3000、梯度矩阵 (188,433)、更新 188 |
| R8 账目与业务码 | 通过 | 17 份 JSONL 窗口账目、5190 条窗口记录、契约问题 0；业务码自检 6/6（2/3/4） |

班级能力结论（由可发布分数生成，六配置排序一致）：`C02 > C05 > C06 > C01 > C04 > C03`；
其中事故涉及的短片段、高补齐班级 `C03` 稳定居末（平均等级分约 29.0），结论不再随 B/W 翻转。

## 证据文件地图

- `data/clips.jsonl`、`data/stress_clips.jsonl`、`data/arrival_snapshot.json`、`data/generation_manifest.json`（含 SHA256）
- `data/truth/reference_truth.json`（逐样本评分/等级 + 规范 B4W4 逐窗口账目）、`data/truth/window_grads.npz`、`data/truth/stress_truth.json`
- `reports/acceptance_summary.json`（机器裁决，含 R1..R8 全部指标）、`reports/acceptance_report.md`（人读报告）
- `reports/runs/<scenario>/ledger*.jsonl`（逐窗口可回看账目）、`run_result.json`/`*_result.json`、`scores.csv`
- `reports/class_ability.csv`、`reports/student_scores.csv`、`reports/publishable_samples.csv`（3000 片全部可发布，`abs_diff=0`）、`reports/config_class_ranking.csv`
- `reports/determinism_diff.json`、`reports/error_contract.json`、`reports/ledger_index.json`、`reports/environment.json`、`reports/orchestrator_timings.json`
- `reports/logs/*.log`（每个子进程的完整 stdout/stderr 与耗时）

## 复现某个班级异常时刻

```bash
# 找到某班级参与的全部窗口（精确按 clip→class 映射过滤）
python3 -m adjudicator.cli window --ledger reports/runs/perf/ledger.jsonl --class C03 --data data
# 查看指定窗口的跳步原因、当时缩放因子、有效/补齐步计数、更新计数与梯度偏差
python3 -m adjudicator.cli window --ledger reports/runs/injection/ledger.jsonl --no 7
```

账目字段含义见 `adjudicator/engine.py` 中 `record` 结构与 `reports/acceptance_report.md`。
