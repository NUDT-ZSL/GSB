# phase-exp-operator · 线索依赖边相位复指数分块近似算子

解谜关卡的线索依赖图中，每条依赖边都带一个相位角，关卡求解器需要计算
`e^{iθ} = cos θ + i sin θ` 来校验路径循环与可达性。逐边调用高精度复指数
随边数线性增长；而简单压低近似精度又会让整周期相位差被误判为循环依赖。

本项目实现一套**误差可控的分块近似算子**：

1. 固定种子生成含常规相位、象限边界相位、整周期倍数相位的样本（带已知真值）；
2. 读取边表与相位序列，逐条校验端点/相位/权重，输出保持原始边序的规范化序列；
3. 象限折叠 + **Cody-Waite 分段常数归约**（记录展开项数），得到小角度相位、
   象限符号因子与归约残差；
4. 按查表位数构造 `sin` 查表，边按块切分，块内用**查表值 + 三阶 Taylor 多项式
   修正**向量化计算 `sin/cos`，逐边保留查表下标与修正量；
5. 以 **float64 直接 `np.cos/np.sin` 的逐边复指数为独立参考**，统计逐元素
   绝对/相对误差、按块分组的最大值与分位、触发误差上限的边编号；
6. 在「查表位数 × 块大小」网格上统计计算步数与实测吞吐，输出误差—吞吐对比表
   与可复算的推荐配置；
7. 每次运行写入**误差账本**（运行记录 + 逐边配置/误差索引），支持按边编号回查。

## 环境与安装

- Python `>= 3.10`（开发验证环境：Python 3.14.4 + NumPy 2.5.5，WSL Ubuntu 26.04）
- 唯一运行依赖：NumPy

```bash
cd phase_exp_operator
python -m pip install -r requirements.txt   # 或 pip install numpy>=1.24
python -c "import numpy; print(numpy.__version__)"
```

运行入口是命令行脚本 `run.py`（安装后也可用 `phase-exp` 控制台命令，见
`pyproject.toml`）。所有输入样本由仓库内生成器按固定种子
`20261204` 产出，不依赖外部数据集或网络。

## 快速开始

```bash
# 1. 生成固定种子样本 -> data/（nodes.txt, edges.csv, phases.csv, sample_manifest.json）
python run.py generate

# 2. 校验边表/相位（全部通过返回 0；有问题返回 1）
python run.py validate

# 3. 网格基准：查表位数 {5,6,8,10,12} × 块大小 {16,64,256,1024}
python run.py benchmark

# 4. 用推荐配置跑完整单流水线（推荐结果见 output/runs/bench_*/recommendation.json）
python run.py run --bits 6 --chunk-size 1024 --cap 1e-8

# 5. 粗表对照运行（会产生触发误差上限的边编号）
python run.py run --bits 5 --chunk-size 64 --cap 1e-8 \
    --run-id run_coarse_b5_c64_capdemo

# 6. 按边编号回查该边在各次运行/各组合下的块号、配置与误差
python run.py query-edge --edge E000027 --combo b5_c64
python run.py query-edge --edge E000004 --latest

# 7. 查看账本中的全部运行
python run.py ledger-list

# 8. 验收自检（12 项：校验/归约残差/象限真值/误差上限/覆盖率/账本回查）
python acceptance_check.py

# 测试
python -m unittest discover -s tests -v   # 或 pytest tests/ -q
```

所有命令均支持 `--data-dir`（默认 `./data`）与 `--output-dir`（默认 `./output`）。

## 算法要点

**Cody-Waite 归约（`phase_exp/reduction.py`）**

对相位 `x` 取 `q = round(x / (π/2))`，用高精度 π/2 拆分出的 float64 常数
分段做 staged 减法：

```
r = ((x - q·term0) - q·term1) - q·term2
term0 = 1.5707963267948966      (0x1.921fb54442d18p+0)
term1 = 6.123233995736766e-17   (0x1.1a62633145c07p-54)
term2 = -1.4973849048591698e-33 (0x1.f1976b7ed8fbcp-110)
```

三项之和与真实 π/2 偏差 `< 1e-49`；`--cw-terms {1,2,3}` 控制展开项数并写入
每条记录。`r ∈ [-π/4, π/4]` 为折减小角度相位（即归约残差）。
`quad = q mod 4` 决定还原符号：

| quad | sin x 取自 | sin 符号 | cos x 取自 | cos 符号 |
| --- | --- | --- | --- | --- |
| 0 | `sin r` | +1 | `cos r` | +1 |
| 1 | `cos r` | +1 | `sin r` | −1 |
| 2 | `sin r` | −1 | `cos r` | −1 |
| 3 | `cos r` | −1 | `sin r` | +1 |

**查表 + 多项式修正（`phase_exp/lut.py`, `phase_exp/operator.py`）**

`bits` 位查表 => `2^bits` 个区间、`2^bits+1` 个等距网格节点
`g_i ∈ [-π/4, π/4]`，步长 `h = (π/2)/2^bits`。采用**最近网格节点**定位，
偏移 `δ = r - g_i ∈ [-h/2, h/2]`。查表得到 `sin g_i`（并在建表时固化
`cos g_i` 作为 Taylor 导数系数），三阶修正为：

```
sin(r) ≈ sin g_i + cos g_i·δ − sin g_i·δ²/2 − cos g_i·δ³/6
cos(r) ≈ cos g_i − sin g_i·δ − cos g_i·δ²/2 + sin g_i·δ³/6
```

修正以 Horner 形式向量化求值；截断误差主项为 `O((h/2)^4)`，随位数每 +1
下降约 16 倍。边按原始顺序切为 `chunk_size` 块，块内 NumPy 向量化。

**独立参考与误差（`phase_exp/reference.py`, `phase_exp/metrics.py`）**

参考路径只做 `ref_re = np.cos(x)`、`ref_im = np.sin(x)`（float64 直接调用），
与归约/查表/修正路径完全独立。逐元素统计
`abs_err = |approx − ref|`（复向量模）与
`rel_err = abs_err / hypot(ref_re, ref_im)`；分位输出 p50/p90/p95/p99/p999/max，
并按块聚合；`abs_err > --cap` 的边记入触发清单。

**计算步数模型（确定性，`operator.count_operator_steps`）**

```
op_steps = 2·(2^bits+1)                         # 建表：每节点 sin+cos
         + n_edges·(1 定位 + 2 次查表 gather + 2·degree 个 Horner 阶段)
         + n_blocks·8                          # 逐块簿记开销
```

其中 `degree = 3`。实测吞吐为算子循环墙钟时间（基准取 5 次重复最小值、
单次运行取 3 次），与步数一并入表；吞吐随块大小增大而提升（Python 块循环
开销摊薄），误差只由查表位数与修正阶数决定，与块大小无关（测试已逐位核对）。

**推荐规则（`phase_exp/pipeline.py:recommend_config`）**

1. 硬约束：组合的最大逐元素误差 `<= --cap`（即触发边数为 0）；
2. 在可行组合中选**最小查表位数**（表更小、步数更少、误差裕度清晰）；
3. 同一位数下选 **`op_steps` 最小**的块大小（块越少簿记开销越低，等价于最大块；并列再比实测吞吐），实测吞吐作为佐证写入依据。

无可行组合时退化为最大误差最小的组合并在报告中标注。

## 本次固定种子运行的验收结果（seed=20261204，1740 边）

样本构成：`normal=1500`（`U(-6π,6π)`）、`boundary=120`（`m·π/2±1e-13..1e-5`
及恰好边界）、`period=120`（`k·2π`, `k∈[-4,4]`），32 个节点；校验 0 问题。

误差—吞吐摘要（cap = `1e-8`，完整表见
`output/runs/bench_*/grid_results.csv`，下列步数/误差为确定性结果）：

| bits | chunk | op_steps | 吞吐 (edges/s，参考值) | max abs err | 触发边数 |
| --- | --- | --- | --- | --- | --- |
| 5 | 64 | 15950 | ~3.0e6 | 1.508e-08 | 160 |
| 5 | 1024 | 15742 | ~2.1e7 | 1.508e-08 | 160 |
| **6** | **1024** | **15806** | **~1.3e7** | **9.420e-10** | **0** |
| 8 | 1024 | 16190 | ~1.4e7 | 3.670e-12 | 0 |
| 10 | 1024 | 17726 | ~2.0e7 | 1.441e-14 | 0 |
| 12 | 1024 | 23870 | ~1.3e7 | 1.910e-15 | 0（接近 float64 底噪） |

推荐 **`bits=6, chunk_size=1024`**：`max|err|=9.42e-10`，相对 cap `1e-8`
有 `10.6×` 裕度，`op_steps=15806`、2 个块；5 位粗表 `max err=1.51e-8`
超上限，160 条边触发（如 `E000027, E000033, E000042, ...`，按块编号见
粗表运行 `output/runs/run_coarse_b5_c64_capdemo/block_metrics.csv`）。

专项验收：

- 整周期样本 120 条：Cody-Waite 归约残差最大 `9.80e-16`（float64 噪声量级，
  与 `np.sin(2πk)` 的库函数残差同源），`q = 4k` 全部成立；在推荐配置下
  近似与逐边参考**逐边完全一致（abs err = 0）**。
- 象限边界样本 120 条：象限与 `m mod 4` 全部一致，最大归约残差
  `9.71e-06`（来自最大 `1e-5` 设计偏移本身），推荐配置下最大近似误差
  `1.69e-21`。
- 覆盖率：1740/1740 边被分块处理，块大小严格划分全集；查表下标全部落在
  `[0, 2^bits]`；四个象限均有样本（分布约 499/433/406/402）。
- 18 个单元/CLI 测试全部通过（`python -m unittest discover -s tests`）。

> 吞吐为本机墙钟测量，随机器负载变化；误差与步数为确定性结果，可复算。

## 产物与账本布局

```
data/
  nodes.txt                 节点集合 N000..N031
  edges.csv                 edge_id,src,dst,weight（原始边序）
  phases.csv                edge_id,phase,kind,truth_m,truth_offset,truth_k,truth_note
  sample_manifest.json      种子/计数/参数
output/
  ledger.jsonl              每次 run/benchmark 一条：配置、误差分布、推荐、产物路径
  edge_ledger.jsonl         每条边 × 每个组合一条：run_id/combo/bits/chunk/block/abs_err/rel_err/trigger
  runs/<run_id>/
    normalized_phases.csv   规范化相位序列（seq_index/orig_index/edge_id/phase/kind）
    reduction.csv           q/quadrant/reduced_angle/cw_residual/项数/符号因子
    blocks.csv              每块：边数、步数、修正量最大值、边界命中、首尾边
    edge_blocks.csv         逐边：块号、查表下标、网格节点、delta、查表 sin、修正量、近似 re/im
    edge_errors.csv         逐边：参考/近似实虚部、abs/rel 误差、cap 标记（rich 版含下标与修正）
    block_metrics.csv       按块：max/分位/触发数/触发边编号清单
    error_summary.json      单次运行全量 JSON 摘要
    report.md               人类可读报告
  runs/bench_<ts>/
    grid_results.csv        20 个组合的步数/耗时/吞吐/误差/触发清单
    recommendation.json     推荐配置、规则与逐条依据
    benchmark_report.md     误差—吞吐对比表 + 推荐 + 验收核对
    combos/<combo_id>/      每个组合的 edge_errors.csv 与 block_metrics.csv
```

按边回查示例（账本为追加写，多次运行都会保留）：

```bash
python run.py query-edge --edge E000027                 # 列出该边全部记录
python run.py query-edge --edge E000027 --combo b5_c64 # 只看某组合
python run.py query-edge --edge E000004 --latest       # 只看最近一次运行
```

## 代码结构

| 模块 | 职责 |
| --- | --- |
| `phase_exp/generator.py` | 固定种子样本生成与真值字段 |
| `phase_exp/io_csv.py` / `validation.py` | 读取、逐条校验、规范化序列 |
| `phase_exp/reduction.py` | 象限折叠 + Cody-Waite 归约与符号因子 |
| `phase_exp/lut.py` | sin 查表构建与最近节点定位 |
| `phase_exp/operator.py` | 分块查表 + 三阶多项式修正 + 象限还原 + 步数模型 |
| `phase_exp/reference.py` | float64 逐边 `sin/cos` 独立参考 |
| `phase_exp/metrics.py` | 绝对/相对误差、分位、按块聚合、cap 触发 |
| `phase_exp/pipeline.py` | 单组合评估、网格遍历、推荐规则、逐边账本记录 |
| `phase_exp/ledger.py` | JSONL 误差账本与按边查询 |
| `phase_exp/reporting.py` | CSV/JSON/Markdown 产物 |
| `phase_exp/cli.py` / `run.py` | 命令行入口 |
| `tests/` | 归约/算子精度/生成器/校验/账本/CLI 共 18 个测试 |

## 设计说明与边界

- 近似算子的误差只取决于 `table_bits` 与多项式阶数；`chunk_size` 只影响分块
  数量、Python 循环开销与步数模型中的块开销，不改变逐元素数值（有测试锁定）。
- 归约在 float64 内完成；对超大相位（如 `|x| ~ 1e3`）归约残差受 float64
  舍入限制在 `~1e-13` 量级，仍远小于默认误差上限。
- Cody-Waite 第三项在当前相位量级下低于 float64 舍入粒度，但其展开项数被
  显式记录，便于设计师在更高精度路径中复用同一常数拆分。
- 本项目聚焦相位复指数算子与误差账本；依赖图的循环/可达性判定消费本算子
  输出的 `e^{iθ}` 与边表，不在本包内实现图算法。
