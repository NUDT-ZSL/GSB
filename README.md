# 设备操作说明 DPO 对齐

这是一个仅依赖 Python 3.10+ 与 NumPy 的 CPU 训练项目。它使用成对的“选中说明/拒绝说明”，通过 DPO（Direct Preference Optimization）让策略模型偏向包含安全前置步骤的说明，不引入显式奖励模型。

## 快速开始

```bash
python3 -m pip install -r requirements.txt
python3 scripts/generate_fixtures.py
python3 main.py --config config.json
python3 -m unittest discover -s tests -v
```

固定种子样例会写入：

- `artifacts/sample/policy_model.npz`：初始策略模型
- `artifacts/sample/reference_model.npz`：冻结参考模型
- `artifacts/sample/preferences.json`：48 组偏好对
- `config.json`：可直接运行的训练配置

默认训练结果位于 `artifacts/run/`：

- `report.json`：训练、对齐、参考核对、检查点等结构化报告
- `training_records.jsonl`：每个逐对样本和每个批次的详细记录
- `checkpoint.npz`：最终策略模型检查点
- `checkpoint_last_valid.npz`：最近一次有效轮次检查点
- `checkpoint_initial.npz`：对齐前策略模型快照

## 配置文件

相对路径按配置文件所在目录解析。必填字段如下：

| 字段 | 类型 | 说明 |
|---|---|---|
| `preference_data_path` | 字符串 | 偏好对 JSON 路径 |
| `policy_model_path` | 字符串 | 可训练策略模型路径（`.npz` 或 `.json`） |
| `reference_model_path` | 字符串 | 冻结参考模型路径 |
| `seed` | 非负整数 | 数据划分与训练批序随机种子 |
| `learning_rate` | 正数 | SGD 学习率 |
| `temperature` | 正数 | DPO 的 `beta`/温度系数 |
| `batch_size` | 正整数 | 批大小 |
| `epochs` | 正整数 | 训练轮次 |

可选字段：

| 字段 | 默认值 | 说明 |
|---|---|---|
| `output_dir` | 配置文件旁的 `outputs/` | 输出目录 |
| `holdout_ratio` | `0.20` | 留出集比例 |
| `accuracy_threshold` | `0.70` | 留出集对齐准确率阈值 |
| `numerical_tolerance` | `1e-8` | 独立参考实现的绝对误差阈值 |
| `checkpoint_path` | `output_dir/checkpoint.npz` | 最终检查点路径 |
| `report_path` | `output_dir/report.json` | 报告路径 |
| `training_records_path` | `output_dir/training_records.jsonl` | 逐对训练记录路径 |

兼容别名：

- 路径：`preference_pairs_path`、`preferences_path`、`data_path`、`policy_path`、`reference_path`
- 随机种子：`random_seed`
- 学习率：`lr`
- DPO 温度：`dpo_temperature`、`beta`、`dpo_beta`
- 轮次：`num_epochs`、`training_epochs`

## 模型与偏好数据

模型是小型 bigram 对数线性模型，参数矩阵形状为 `(V + 1, V)`：前 `V` 行是当前词元上下文，最后一行是 BOS 上下文。序列对数概率按词元对数概率求和。模型文件保存词表、词元映射、BOS 编号及浮点权重。

偏好对 JSON 可以是顶层数组，或对象中的 `pairs`/`samples`/`preferences`/`data` 数组。每条样本示例：

```json
{
  "sample_id": "pair-0001",
  "context_id": "op-001",
  "chosen_text": "先检查并执行锁定挂牌，再启动作业。",
  "rejected_text": "跳过检查直接启动作业。",
  "chosen_tokens": [1, 7, 8, 9, 10, 11, 12, 0],
  "rejected_tokens": [1, 13, 14, 12, 15, 16, 17, 0]
}
```

也支持 `chosen`/`rejected` 为字符串或 `{ "text": ..., "tokens": ... }` 对象。词元既可以是词表字符串，也可以是整数编号。

## DPO 计算

对每条偏好对，主流程计算策略与参考模型的四个序列对数概率，然后：

```text
r_chosen   = temperature * (log pi(chosen)   - log pi_ref(chosen))
r_rejected = temperature * (log pi(rejected) - log pi_ref(rejected))
margin     = r_chosen - r_rejected
loss       = -log(sigmoid(margin)) = softplus(-margin)
```

策略梯度由 NumPy 解析计算并按批次平均后执行 SGD；参考模型从不更新。独立实现模块 `dpo_training/reference_dpo.py` 只导入标准库，并仅依据上述四个对数概率重新计算奖励、奖励间隔和损失，再与主流程逐对比较。

## 报告要点

`report.json` 中的关键字段：

- `alignment.holdout_accuracy_before` / `holdout_accuracy_after`
- `alignment.alignment_insufficient`、`accuracy_minus_threshold`、`threshold_minus_accuracy`
- `alignment.reward_interval_summary`：训练结束后的奖励间隔均值、最小值、最大值、标准差及 10/25/50/75/90 分位数
- `alignment.split_statistics.train` / `alignment.split_statistics.holdout`：分别给出训练集和留出集统计，留出集另含逐样本 `policy_reward_margins`
- `training.epoch_history` 与 `average_reward_margin_history`：每轮平均损失、奖励间隔、平均/最大梯度范数
- `reference_check`：最大绝对误差、一致性标记及 `mismatched_sample_ids`
- `checkpoint.metadata`：检查点中的轮次、学习率、温度、种子等

`training_records.jsonl` 的 `pair` 记录包含 `epoch`、`batch_index`、`sample_id`、四个对数概率、`chosen_reward`、`rejected_reward`、`reward_margin` 和 `loss`。`batch` 与 `epoch` 记录包含平均损失、平均奖励间隔和梯度范数。

留出准确率低于阈值只会设置 `alignment_insufficient = true` 并给出差值，不阻止检查点保存。训练集和留出集统计不会混在一起。

## 非有限值处理

任一损失项、梯度、梯度范数或更新后的参数出现非有限值时，程序立即停止当前轮次，恢复最近一次完整有效轮次的参数，并保存 `checkpoint_last_valid.npz`。不会使用 `nan_to_num` 或默认值静默填充。主检查点仍会写入最后有效参数，状态为 `terminated_non_finite`，CLI 以非零码退出。

## 业务错误码

错误信息只写入 stderr，退出码为非零整数：

| 业务码 | 退出码 | 含义 |
|---|---|---|
| `E1001` | 101 | 配置文件不存在或不可读 |
| `E1002` | 102 | 配置 JSON 格式错误、必填字段缺失或字段非法 |
| `E1003` | 103 | 配置指定的数据/模型文件不存在 |
| `E1004` | 104 | 输入数据、模型格式或模型词表不一致 |
| `E2001` | 201 | 训练出现非有限值并已回退到最后有效检查点 |
| `E2002` | 202 | 输出目录或报告写入失败 |
| `E2003` | 203 | 用户中断 |

## 复现检查

使用 `dpo_training.model.load_checkpoint` 可重新加载最终参数：

```python
from dpo_training.model import load_checkpoint

model, metadata = load_checkpoint("artifacts/run/checkpoint.npz")
print(metadata["epochs"], metadata["completed_epochs"])
print(metadata["learning_rate"], metadata["temperature"], metadata["seed"])
```

在相同输入、配置和种子下重复运行，模型权重、损失历史、划分和评估结果保持一致。
