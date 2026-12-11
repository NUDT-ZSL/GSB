# RootBatch — 根系生长序列长度预算打包判别内核

面向植物表型观测站点的夜间批次作业：把当日采集的根系生长序列按**有效位置总长度预算**
原子打包成训练窗口，输出每条序列的**株型类别、四类判别概率、逐有效位置计权中间量**与
**唯一归属表**，并给出当日批次的两档裁决——`ARCHIVE`（可入档）或 `REWINDOW`
（需重新归窗/向观测框回询）。

原题面全文见 [`docs/task-statement.md`](docs/task-statement.md)，字段与输出契约见
[`docs/contract.md`](docs/contract.md)。

## 针对题面故障的根因修复

| 题面现象 | 根因 | 本内核做法 |
| --- | --- | --- |
| 跨窗口边界序列被算成两条、各自计权 | 打包按长度切分序列、拼接处无原子归属 | 序列**原子归属**：任何 `sequence_id` 只进一个窗口；超长序列独占 `oversize` 窗口；归属表每唯一标识一行 |
| 重复序列标识计两次 | 未做标识归并 | `dedup_ledger.csv` 按 `sequence_id` 归并，首条为规范记录，重复行只入台账、不进判别账目 |
| 同一植株类别/概率与逐条参照对不上，拼接处偏差大 | 填充值进入编码器、掩码/池化口径与逐条前向不一致、窗口间状态泄漏 | Torch 窗口批算与 NumPy 逐条参照使用**同一公式、同一 float64 权重**；填充槽先写 `pad_value` 再乘有效掩码，所有计权/池化只在有效位置进行 |
| 零有效序列概率偏低或被静默剔除 | 空序列走零向量均值/softmax 退化或被过滤 | 零有效序列使用参数束中的站点先验 `empty_logits` 给出稳定类别/概率，照常输出、计入一致率，只是不进入计权分母 |
| 改填充分量取值后偏差形态变化 | 填充值参与了计算 | 填充在编码前被掩码清零，`--pad-value 0` 与非零固定值两次运行**逐字节一致**（验收实测漂移为 0） |
| 入场顺序重排后窗口中间量漂移 | 贪心打包依赖输入顺序 | 默认 `canonical` 规范排序（`-有效长度, sequence_id`）+ 首次适应，重排输入得到完全相同的窗口划分 |
| 填充位置被计权、窗口计权总数对不上 | 权重求和未掩码 | 计权量 `w=softplus(u)*mask`，窗口计权和只含有效位置；每窗口输出填充审计（误计权位置数恒 0） |
| 丢弃/延后无依据、观测框不可定位 | 缺少处置台账 | `dispositions.csv`、`rewindow_manifest.csv`、`requery_by_box.csv` 每条带 `sequence_id + box_id + reason_code + 原因 + 动作`，不可定位条目数闸门为 0 |

## 快速开始

环境：Linux/WSL，Python ≥ 3.10，`numpy`、`torch`（CPU 即可）、`pytest`。

```bash
# 1) 生成 edge/base/triple 三档确定性数据、模型束与逐条独立参照（固定种子）
bash scripts/generate_data.sh

# 2) 单元测试（14 项，覆盖契约/归属/边界/对齐/不变性/定位/资源档位）
python3 -m pytest -q

# 3) 单档当日批次（base，预算 192 个有效位置）
python3 -m rootbatch.cli run \
  --sequences data/base/sequences.jsonl \
  --bundle data/model_bundle.pt \
  --reference data/base/reference \
  --out artifacts/run-base --budget 192 --strict-gates

# 4) 全矩阵验收（9 个对齐用例 + 顺序/填充不变性 + 6 个受限窗口 + CLI 冒烟
#    + 单测 + base/triple 资源子进程测量），报告写入 artifacts/rootbatch-acceptance/
bash scripts/run_acceptance.sh
# 或：python3 tools/evaluate.py
```

一键自检：`bash build.sh`（生成数据 → pytest → 全矩阵验收）。

接入评测注入的同规格外部数据时，把 `--sequences/--bundle/--reference` 指向对应文件即可，
格式见 [`docs/contract.md`](docs/contract.md)。没有 `--reference` 时 `run` 会用内置
NumPy 逐条独立 oracle 现场比对。

## 交付物

`run` 在 `--out` 下写出 12 个文件：`sequence_predictions.csv`（逐序列类别/概率）、
`position_weights.csv`（逐有效位置计权中间量，带 `valid_position`/`obs_index` 定位）、
`assignments.csv`（唯一归属表）、`dedup_ledger.csv`、`window_accounting.csv`、
`dispositions.csv`、`rewindow_manifest.csv`、`requery_by_box.csv`、
`alignment_diffs.csv`（越界定位）、`position_alignment.csv`（全量逐位置对照）、
`alignment_report.json`、`verdict.json`。

`verdict.json` 的 `decision` 为 `ARCHIVE`（全部质量/归属/计权闸门通过且无延后）或
`REWINDOW`（存在窗口上限延后或闸门失败，`blockers` 与 `rewindow_manifest` 给出
可定位条目）；`requery_tickets` 按观测框汇总零有效/无效观测回询工单。

## 本机验收结果（WSL Ubuntu，CPU PyTorch 2.15 / NumPy 2.5 / Python 3.14）

以下为固定种子数据上的实测（详见 `artifacts/rootbatch-acceptance/acceptance_report.json`）：

- 对齐矩阵 edge/base/triple × 多预算（32–768）× 顺序/填充/窗口上限共 20 个用例：
  **类别不一致 0 条、一致率 1.000000**（界限 99.5% / ≤3）；
  最大概率相对偏差约 `2e-14`（界限 2%）；最大逐位置计权相对偏差约 `7e-15`（界限 1e-3）；
  最大窗口计权和相对偏差约 `7e-16`。
- 填充 `0` vs `-17.31`：类别/概率/逐位置/窗口中间量漂移全部为 **0**；
  `source/shuffle/reverse` 三种入场顺序：窗口中间量漂移 **0**（界限 1e-5）。
- 归属审计：重复计入、漏计、双归属、错框均为 **0**；归属表行数 == 唯一标识数
  （base：258 条原始上报 → 240 唯一序列、18 条重复归并；edge 含 4 条重复）。
- 边界全覆盖并计入一致率：零观测空序列、全无效零有效序列（base 15 条）、
  单观测（base 21 条）、超长（base 28 条 L>192，edge 最长 420）。
- 受限窗口用例（如 base `--max-windows 4/8`、triple `24/10`）：延后清单与归属表
  逐 ID 对应、每条带观测框与原因、不可定位 0；延后序列仍全部判别且对齐闸门通过，
  裁决正确转为 `REWINDOW`。
- 资源（独立子进程基准，多轮块中位数；RSS 取 `/proc/self/status` VmHWM）：
  base 打包/逐条耗时倍数约 **0.81**（界限 2.2）、峰值 RSS 约 **268 MiB**（界限 384）；
  triple 倍数约 **0.67–0.97**（高负载下，界限 2.6）、RSS 约 **328 MiB**，
  三倍/base 内存比约 **1.22**（界限 1.6）。
- `python3 -m pytest -q`：14 项测试全部通过；CLI `--strict-gates` 冒烟退出码 0。

> 注：验收在整机高负载（load 50+，同机并行多个评测任务）时墙钟会变长，
> 但耗时倍数与内存指标基于重复计时中位数与进程高水位，结论不受影响。

## 代码结构

```
rootbatch/
  schema.py        序列契约与严格 JSONL/JSON 解析、入场顺序重排
  bundle.py        float64 模型束存取
  train_model.py   固定种子确定性训练（与推理同构的掩码计权池化）
  model.py         NumPy 逐条独立参照 + Torch 窗口掩码批算（同一公式）
  packing.py       去重、原子打包、唯一归属、延后/回询台账
  reference.py     逐条参照生成与外部参照读取
  compare.py       类别/概率/逐位置/窗口总量对齐、归属与填充审计、越界定位
  outputs.py       11 类 CSV/JSON/JSONL 交付物
  pipeline.py      单档编排与 ARCHIVE/REWINDOW 裁决
  benchmark.py     打包 vs 逐条耗时与峰值 RSS 测量
  acceptance.py    全矩阵验收与报告
  generate.py      edge/base/triple 确定性数据生成
  cli.py           generate/reference/run/benchmark/acceptance
tests/test_rootbatch.py
scripts/           generate_data.sh / run_acceptance.sh
tools/evaluate.py  评测入口
docs/              task-statement.md（题面原文）/ contract.md（契约）
```
