# 地方志长上下文 RoPE 外推内核

这是一个仅依赖 NumPy 的可复现实验内核，用于回答地方志继续预训练中的三个问题：

- 应该只缩放外推频段、整体放大底数，还是延长训练？
- 缩放后短条目的既有性能是否保持不变？
- 长段落困惑度在哪个长度段开始劣化，收益来自频段缩放还是更多训练步数？

内核包含分段频段配置、逐层逐头旋转角、独立的标量参考计算器、位置/头维度分块 SDPA、手写前反向训练、确定性语料生成、分段/分领域困惑度、自动拐点判定、2x2 因素分解和短距离复核。

## 环境

要求 Python 3.10+ 和 NumPy：

```bash
python3 -m pip install -r requirements.txt
```

## 一键运行

```bash
python3 -m rope_extrapolation --output-dir results
```

默认配置为：

- 原训练长度 `128`，目标上下文长度 `512`；
- 层数 `2`、头数 `4`、头维度 `16`、`d_model=64`；
- 通道分组大小 `2`，保护前 `4` 个高频组，其余组使用外推底数；
- 固定语料/模型/样本顺序种子 `20261204`；
- 基线训练 `24` 步，延长训练 `48` 步；
- 短段困惑度允许的相对上浮容差为 `0.1%`；
- 相邻长度段困惑度增幅阈值 `5%`，长段有效改善门槛 `1%`。

常用参数均可通过 `python3 -m rope_extrapolation --help` 查看。例如测试更保守的缩放系数：

```bash
python3 -m rope_extrapolation \
  --output-dir results-scale-1p5 \
  --scaling-factor 1.5 \
  --protected-group-count 5
```

## 频段公式

第 `i` 个通道对的角频率为：

```text
theta_i = base_i ** (-2 * i / head_dim)
```

短距离保护组始终使用原始底数 `base`。默认 `dynamic_ntk` 策略下，外推组底数为：

```text
base_scaled = base
            * (scaling_factor * target_context_length / original_train_length)
              ** (head_dim / (head_dim - 2))
```

位置是零基的：

- `position < original_train_length`：所有组都使用原始频率，因此旋转角与未外推模型逐元素完全一致；
- `position >= original_train_length`：保护组继续使用原始频率，外推组切换到 `base_scaled`。

因此 `position = original_train_length - 1` 到 `original_train_length` 的相邻位置相位差会显示出跨段角度跳变。`results/rope/phase_boundary_diffs.csv` 同时给出保护/外推分组边界和训练边界处的相位差。

## 结果文件

主要证据写入 `results/`：

- `rope/scaled_frequency_config.json`：缩放底数、公式、分组和完整配置；
- `rope/frequency_bases.csv`：逐层、逐头、逐通道对的基础/缩放底数与频率；
- `rope/rotary_angles.csv`：逐层、逐头、逐位置、逐通道对的缩放旋转角（弧度）；
- `rope/baseline_rotary_angles.csv`：同尺寸的基线旋转角；
- `rope/layer_head_rotary_angles.npz`：供程序化比较的角度张量；
- `rope/phase_boundary_diffs.csv`：训练/外推边界及频道分组边界的相邻相位差；
- `rope/short_angle_exactness.json`：原训练窗口内短位置精确相等证据；
- `rope/independent_reference_check.json`：与独立标量参考计算器的核对结果；
- `block_invariance.json`：整段前向与位置/头维度分块前向的逐层误差；
- `runs/<run>/train_loss.csv`：逐步训练损失；
- `runs/<run>/step_segment_ppl.csv`：每一步各长度段验证困惑度；
- `final_segment_ppl.csv`、`final_domain_ppl.csv`：最终长度段/长度段+领域统计；
- `length_degradation_knees.csv`：由相邻段增幅阈值自动判定的拐点；
- `comparison.json`、`factor_contributions.csv`：四组配置与长段困惑度因素分解；
- `recommendation.json`：短距离复核、推荐配置及是否应启用外推；
- `acceptance.json`：全部验收断言汇总。

四组训练对照共享同一初始化、语料和样本顺序：

1. `baseline`：基线角度、基础步数；
2. `scale_only`：缩放角度、基础步数；
3. `steps_only`：基线角度、延长步数；
4. `both`：缩放角度、延长步数。

因素分解使用长段困惑度降幅，正值表示改善：

```text
scaling_at_base_steps       = ppl(baseline) - ppl(scale_only)
scaling_at_extended_steps   = ppl(steps_only) - ppl(both)
steps_without_scaling       = ppl(baseline) - ppl(steps_only)
steps_with_scaling          = ppl(scale_only) - ppl(both)
interaction                 = total - average_scaling - average_steps
```

推荐只会在短段困惑度不超过同一训练预算对照的 `0.1%` 相对容差、且短位置角度逐元素完全一致时成立。即使短段复核通过，若长段相对改善不足 `1%`，`enable_extrapolation` 仍为 `false`，避免把数值抖动误判为收益。

## 默认运行结论

`results/` 中的默认证据包给出了以下结果：

- 短位置旋转角与基线逐元素相等，最大绝对差为 `0`；
- 超长位置与独立标量参考计算器的最大绝对差为 `0`；
- 位置/头维度分块 SDPA 与整段前向的逐层最大误差约 `1.38e-17`；
- 相同种子重新生成语料完全一致；
- 基线、仅缩放、仅加步、两者同时的长段困惑度分别约为 `66.49`、`66.49`、`35.52`、`35.52`；
- 仅加步配置把长段绝对困惑度降低约 `30.97`，但长段相对中段的 PPL 增幅仍为 `9.02%`，拐点仍在 `long`；
- 频段缩放的平均主效应约为 `-0.00012`（负数表示轻微变差），没有达到 `1%` 的有效改善门槛；
- 短段复核通过，但 `enable_extrapolation` 为 `false`：在当前语料与训练预算下，单靠该频段缩放不足以消除长度劣化。

这组数字是确定性可复现证据，不是写死的结论；修改缩放系数、保护组数、训练预算或语料种子后重新运行，会得到新的拐点与推荐。

## Python API

```python
import numpy as np

from rope_extrapolation import (
    RopeConfig,
    check_rope_config,
    compute_rope_angles,
    independent_reference_angles,
    verify_reference,
)

config = RopeConfig(
    original_train_length=128,
    target_context_length=512,
    scaling_factor=2.0,
    head_dim=16,
    channel_group_size=2,
    protected_group_count=4,
)

angles = compute_rope_angles(config, layer_count=2, head_count=4)
reference = independent_reference_angles(config, layer_count=2, head_count=4)
check = verify_reference(config, layer_count=2, head_count=4)
```

错误码：

- `E_ROPE_CFG`：配置非法，`field` 指出具体字段；
- `E_ROPE_BLOCK`：分块与整段 SDPA 的层输出超过容差；
- `E_ROPE_SHORT`：候选缩放配置使短段困惑度超过允许容差。

非抛异常的配置校验可直接使用 `check_rope_config(values)`，返回 `ok`、`code` 和 `field`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖配置错误字段、短位置逐元素相等、独立参考计算、确定性语料、分块 SDPA 一致性、手写反向传播的有限差分核对，以及阈值驱动的拐点判定。
