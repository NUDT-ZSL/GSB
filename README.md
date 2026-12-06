# 深海观测站分段 Softmax 审计内核

本目录提供一套本地可复跑的 Python/NumPy 算子内核：把一个时刻的多通道声学与压力特征按固定段长切段，逐段计算段最大值与减最大值后的指数和，再用整行最大值统一重缩放，得到数值稳定的归一化概率。每次运行都会生成严格 JSON 报告，记录段账目、重缩放系数、logsumexp、饱和位置与 FP32 参考误差。

## 环境准备

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

当前环境已验证 Python 3.14 与 NumPy 2.x。

## 快速运行

```bash
python3 run.py --config configs/default.json \
  --output reports/kernel_report.json
```

入口读取固定种子、分段长度集合、FP16 饱和范围、NaN 策略和容差，生成样本后自动运行全部配置，输出报告并打印摘要。默认配置的主要结果是：

```text
random_seed = 20261207
shape = 8 x 16
segment_lengths = 2, 4, 6, 8
primary_segment_length = 4
FP32 最大绝对误差 ~= 1.88e-8
分段长度间最大绝对差异 ~= 2.78e-17
不一致时刻 = []
```

重新读取并逐字段复核报告：

```bash
python3 verify_report.py --report reports/kernel_report.json
```

复核会从报告内嵌配置和矩阵重新生成同种子样本、重算全部段账目与参考路径，并逐叶子字段比较。默认报告会核对约 9849 个字段，差异数为 0。

## 分段长度切换

```bash
python3 switch_config.py --config configs/default.json \
  --segment-length 3 \
  --report reports/kernel_report.json \
  --diff-output reports/kernel_report_switch_3_diff.json
```

切换工具在写配置前校验新段长是正整数且不超过行宽；通过后更新 `primary_segment_length`，必要时加入 `segment_lengths`，自动重跑报告和全量一致性核对，并写出：

- 配置字段差异，例如 `primary_segment_length: 4 -> 3`；
- 逐时刻概率差异项与最大误差；
- 行账目变化，包括边界、行最大值、归一化分母、logsumexp、饱和计数；
- 切换前后 FP32 参考状态与切换后的跨段一致性状态。

## 核心算法

对第 `r` 行和段 `i = [s_i, e_i)`：

1. 段边界由 `segment_ranges(columns, segment_length)` 生成；除最后一段外长度严格等于配置段长，最后一段最多为配置段长，所有段连续覆盖 `[0, columns)`。
2. `m_i = max(x[s_i:e_i])`。
3. 对段内每个有效元素计算 `e_ij = exp(x_ij - m_i)`，并按策略饱和到低精度可表示范围。
4. 段指数和为 `s_i = sum_j e_ij`。
5. 行最大值为 `M = max_i(m_i)`，段重缩放系数为 `c_i = exp(m_i - M)`。
6. 统一分母为 `D = sum_i(s_i * c_i)`，行重缩放系数为 `1 / D`。
7. 概率为 `p_ij = e_ij * c_i / D`，因此整行和为 1。
8. `logsumexp = M + log(D)`。

第 5、7 步的指数不会超过 1，因而稳定路径本身不会出现正指数上溢。为保留原始动态范围的诊断证据，策略还支持 `raw_exponent_audit`：额外检查未平移的 `exp(x_ij)` 是否越过低精度上下界，记录截断前值但**不参与求和**。默认极值行 `x = 14` 的原始指数约 `1.20e6 > 65504`，标记 `overflow`；`x = -20` 的原始指数约 `2.06e-9 < 5.96e-8`，标记 `underflow`。

NaN/Inf 输入不会被传播到概率：

- 部分非有限值的元素从段最大值、段指数和与最终概率中排除；对应概率位置为 0，其余位置重新归一化。
- 整行均非有限时，按配置回退为有限均匀分布。
- 报告中的输入矩阵用 JSON `null` 表示非有限值，同时在 `sample.nonfinite_positions` 与 `invalid_input_positions` 保留位置和来源标记。

## 报告字段

`reports/kernel_report.json` 为严格 JSON，不含未加引号的 `NaN`/`Infinity`。

- `config` / `config_snapshot`：完整配置与影响结果的快照。
- `sample`：固定种子生成器、通道名、注入记录、输入矩阵、非有限位置和 SHA-256 矩阵摘要。
- `runs`：每个分段长度下的完整运行结果，包括 `probabilities`、`row_ledger`、`saturation`。
- `row_ledger[row]`：该时刻的 `segment_boundaries`、每段 `max_value`、`exp_sum_shifted`、`rescale_factor_to_row_max`、`normalization_denominator`、`normalization_rescale_factor`、`logsumexp`、逐元素概率和饱和摘要。
- `saturation.positions`：每个饱和事件的 `stage`、`cause`、`raw_exponent`、`raw_value`、`raw_value_text`、`saturated_value`。`cause` 明确区分 `overflow` 与 `underflow`。
- `independent_fp32_reference`：不经过分段账目的逐行 FP32 全量 Softmax，含参考概率、最大绝对/相对误差和不一致时刻。
- `reference_comparisons`：每个分段长度与 FP32 参考的逐时刻比较。
- `cross_config_consistency`：全部段长相对主段长的逐行概率对照、差异项清单与容差结论。
- `acceptance`：边界覆盖、有限性、整行非全零、参考路径、跨段一致性、饱和双成因、NaN 处理与总体 `overall_pass`。

## 固定种子样本与注入

`configs/default.json` 中的 `sample.injections` 默认为：

- 第 1 行全部置为 `14.0`，触发 FP16 原始指数上溢诊断；
- 第 2 行全部置为 `-20.0`，触发 FP16 原始指数下溢诊断；
- 第 3 行在列 `2, 7, 11` 注入 NaN，其余有效元素填充 `2.75`；
- 第 6 行整行注入 NaN，用于验证全无效行的有限均匀回退。

相同 `random_seed` 与相同配置会生成逐位一致的 FP32 矩阵；报告保存矩阵 SHA-256，`verify_report.py` 会重新生成并核对。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：段边界严格性与整行覆盖、全部段长的稳定性、FP32 参考逐元素比对、极值上溢/下溢、部分与整行 NaN、固定种子复现、跨段概率一致性、严格 JSON 回读、配置切换校验与自动重跑。
