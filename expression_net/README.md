# 复合激活层数值稳定与梯度核对（语音情绪 → 表情参数）

纯 NumPy 离线项目：用固定种子合成“语音情绪特征 → 表情参数”配对样本，
训练一个小型表情生成网络，并对其中的复合激活层
（`LayerNorm/RMSNorm` → 仿射 → `GELU/Sigmoid`）做逐层前向统计、
手工推导反向传播、独立自动微分逐元素比对与数值稳定性检查。

整个项目不依赖任何网络或自动微分框架，主梯度全部由手工雅可比链式法则实现。

## 1. 环境准备

- Python 3.10+（已在 Python 3.14 + NumPy 2.5 验证）
- 仅需 NumPy

```bash
python3 -m venv .venv && source .venv/bin/activate   # 可选
pip install -r requirements.txt                       # 仅 numpy
```

## 2. 题型配置

`configs/` 下提供四种归一化/激活组合，外加一个 `default.json`：

| 配置文件 | 归一化 | 激活 |
| --- | --- | --- |
| `layernorm_gelu.json` | LayerNorm | GELU(tanh 近似) |
| `layernorm_sigmoid.json` | LayerNorm | Sigmoid |
| `rmsnorm_gelu.json` | RMSNorm | GELU(tanh 近似) |
| `rmsnorm_sigmoid.json` | RMSNorm | Sigmoid |

关键稳定性参数：`epsilon`、`variance_floor`、`extreme_input_clip`、
`gelu_sat_thresh`、`sigmoid_sat_thresh`、`grad_protect_floor`。

## 3. 三个运行入口

所有脚本均支持 `--config <名称>`，可离线重复运行，结果由固定种子确定。

### 3.1 固定种子样本生成

```bash
python3 generate_data.py --config default
```

产出 `artifacts/data/dataset.npz`（train/val/extreme 三个划分）与
`dataset_summary.json`。生成器按情绪强度带（calm/neutral/intense/peak）
采样，并注入大正值、大负值、极小方差、混合极值四类样本，覆盖饱和与极值场景。

### 3.2 梯度比对入口

```bash
python3 grad_check.py --config default          # 单一组合
python3 grad_check.py --all-combos              # 四种组合全量核对
```

包含三道独立核对，产物在 `artifacts/gradcheck/`：

1. 手工复合层 vs 自写反向模式 AD（`reference_autodiff.py`）；
2. 反向模式 AD vs 中心有限差分（第二独立基准）；
3. 全网络手工梯度 vs 参考 AD 网络。

每个张量都输出最大绝对误差、最大相对误差、平均绝对误差以及误差最大元素的
多维位置与该位置的参考/候选值。

### 3.3 稳定性检查入口

```bash
python3 stability_check.py --config layernorm_sigmoid
```

人工构造饱和区、极小方差、极端值与超大量级输入，逐元素判定是否落入
溢出/下溢/饱和/极小方差保护分支，并记录保护前后数值差异，产物在
`artifacts/stability/stability_<norm>_<act>.json`。

### 3.4 训练入口

```bash
python3 train.py --config default
# 可选诊断：向第一个复合层注入受控梯度扰动，观测“梯度误差→表情匹配误差”关联
python3 train.py --config default --inject-gradient-noise
```

产物在 `artifacts/training/`：

- `loss_curve_*.csv`：逐轮学习率、训练/验证损失、训练/极值 RMSE、梯度误差；
- `param_trajectory_*.csv`：每个参数张量逐轮更新量范数轨迹；
- `training_report_*.json`：NaN/Inf 核对、逐层梯度误差、饱和健康度、关联分析；
- `correlation_report_*.txt`：可读关联报告。

### 3.5 一键全流程

```bash
bash run_all.sh
```

## 4. 数值稳定策略

- **中心化**：LayerNorm 先减行均值再求方差，避免大数平方导致的精度损失。
- **eps 与方差下限**：`var_used = max(var_raw, variance_floor)`，
  再以 `1/sqrt(var_used + epsilon)` 求逆标准差，极小方差不会被放大到溢出。
- **极端输入保护**：进入归一化前对 `|x| > extreme_input_clip` 的元素裁剪，
  逐元素记录 `overflow_guard_mask`。
- **饱和区保护/诊断**：GELU/Sigmoid 在大参数下进入饱和，前向用稳定分支
  （Sigmoid 正负参数分支、GELU 内部裁剪），反向精确计算激活导数并额外输出
  近消失（`< grad_protect_floor`）元素占比，便于判断梯度消失来源。
- 主反向传播始终回传**精确**梯度以通过 AD 核对；保护下限仅作为诊断量输出，
  不替换真实数学梯度。

## 5. 手工雅可比链式法则（要点）

记归一化输出 `x_hat`、预激活 `z`、激活输出 `a = act(z)`。

- 激活为逐元素：`dL/dz = dL/da * act'(z)`。
- LayerNorm（`N` 为特征维，`inv_std = 1/sqrt(var+eps)`）：
  `dL/dx = inv_std/N * [N·g − Σg − x_centered·Σ(g·x_centered)/(var+eps)]`，
  其中 `g = dL/dx_hat`；`dL/dγ = Σ(dL/dz · x_hat)`，
  `dL/dβ = Σ dL/dz`。
- RMSNorm（无均值、无偏置）：
  `dL/dx = inv_std·g − x·(Σ(g·x)·inv_std)/(N·(mean(x²)+eps))`。

完整实现见 `src/composite.py` 的 `CompositeActivation.backward`。

## 6. 目录结构

```
expression_net/
├── configs/                 # 四种题型组合 + 默认配置
├── src/
│   ├── composite.py         # 复合激活层：稳定前向 + 手工反向 + 稳定性记录
│   ├── network.py           # Linear 与表情生成网络（手工前向/反向）
│   ├── reference_autodiff.py# 独立反向模式 AD + 中心有限差分
│   ├── reference_network.py # 基于 AD 的参考网络
│   ├── synthetic.py         # 固定种子确定性配对样本生成器
│   ├── trainer.py           # 训练循环、回退学习率、关联分析
│   └── utils.py             # 配置/误差统计/有限性检查/报告工具
├── generate_data.py         # 样本生成入口
├── grad_check.py            # 梯度比对入口
├── stability_check.py       # 稳定性检查入口
├── train.py                 # 训练入口
├── run_all.sh               # 一键全流程
├── requirements.txt
└── artifacts/               # 全部运行产物（数据/梯度/稳定性/训练）
```

## 7. 验收结论

- 前向输出与手工反向梯度同独立 AD 逐元素一致（全网络最大绝对误差约 1e-16，
  复合层约 1e-8；有限差分自身误差约 1e-4 属正常）。
- 饱和区/极小方差/极端输入全部有限，逐元素保护分支与前后差异均落盘。
- 四种配置端到端训练损失均单调非增，且无任何 NaN/Inf。
