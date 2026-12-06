# 化学实验指令多任务蒸馏对照工具

本仓库提供一套完全离线的 NumPy 训练与对照工具，用于比较“实验现象描述识别”
和“操作步骤识别”两个任务在联合训练、单任务训练、不同蒸馏温度及不同任务损失
权重下的留出准确率、软目标熵、梯度尺度和遗忘幅度。

工具不依赖真实化学实验语料、教师模型权重或外部服务。样本与教师软标签由固定种子
生成入口生成，训练、评估、检查点和报告均在本机单进程内完成。

## 环境

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

只依赖 NumPy。默认在 Python 3.10+ 下运行。

## 快速开始

生成固定种子数据并校验：

```bash
python -m chem_distill generate \
  --seed 20261207 \
  --output artifacts/chemistry-distillation/dataset.json

python -m chem_distill validate \
  --dataset artifacts/chemistry-distillation/dataset.json
```

运行完整对照实验（数据生成、两个单任务基线、温度×权重矩阵、推荐与报告）：

```bash
python -m chem_distill experiment \
  --seed 20261207 \
  --output-dir artifacts/chemistry-distillation
```

本次默认配置运行约一分钟，产物约 23 MB。完成后查看：

- `artifacts/chemistry-distillation/report.md`：面向教研组的完整报告
- `artifacts/chemistry-distillation/sensitivity.csv`：配置敏感性表
- `artifacts/chemistry-distillation/recommendation.json`：推荐配置及证据
- `artifacts/chemistry-distillation/runs/<run_id>/metrics.json`：逐轮逐任务账目
- `artifacts/chemistry-distillation/runs/<run_id>/checkpoints/`：训练检查点

只训练并持久化一个配置：

```bash
python -m chem_distill train \
  --dataset artifacts/chemistry-distillation/dataset.json \
  --output-dir artifacts/chemistry-distillation \
  --run-id manual_t2_w10 \
  --temperature 2 \
  --phenomenon-weight 1 \
  --procedure-weight 10
```

回看某个运行的逐轮损失分量与准确率：

```bash
python -m chem_distill show \
  --output-dir artifacts/chemistry-distillation \
  --run-id mt_T2p00_PH1p00_PR10p00 \
  --epoch 100

python -m chem_distill show \
  --output-dir artifacts/chemistry-distillation \
  --run-id mt_T2p00_PH1p00_PR10p00 \
  --all

python -m chem_distill show \
  --output-dir artifacts/chemistry-distillation \
  --list
```

检查某轮检查点是否可重新装载且参数校验和一致：

```bash
python -m chem_distill show \
  --output-dir artifacts/chemistry-distillation \
  --run-id mt_T2p00_PH1p00_PR10p00 \
  --verify-checkpoint checkpoints/epoch_0100.npz \
  --checkpoint-dataset artifacts/chemistry-distillation/dataset.json
```

## 数据生成入口

`chem_distill.data.generate_dataset` 是固定种子样本与教师软标签的统一入口。
默认样本划分：

| 划分 | 现象描述 | 操作步骤 |
|---|---:|---:|
| 训练 | 600 | 60 |
| 留出 | 240 | 240 |

训练集故意构造为 10:1 样本量失衡，留出集按任务均衡，便于直接观察少数任务是否
被多数任务主导。可用命令行参数修改样本数、最大词元长度和教师软标签生成温度。

每条样本包含：

```json
{
  "sample_id": "train-phenomenon-0000",
  "instruction": "...",
  "task": "phenomenon",
  "hard_label": 0,
  "teacher_soft_label": [0.1, 0.2, 0.3, 0.4],
  "split": "train"
}
```

教师软标签由固定种子的合成教师 logits 在统一温度 `teacher_temperature`（默认 4.0）
下 softmax 生成并保存。学生实验中的温度只作用于该固定概率向量和当前学生 logits，
不会重新生成或改写原始教师分布。

## 数据校验

`load_dataset` 和 `validate_dataset_package` 逐条检查：

- `instruction`：非空字符串
- `task`：`phenomenon` / `procedure` 及其任务元数据一致
- `hard_label`：整数且位于任务类别范围内
- `teacher_soft_label`：维度等于任务类别数、全为有限非负数、总和为 1
- `sample_id`：全局唯一

错误路径精确到字段，例如：

```text
splits.train[0].teacher_soft_label: soft labels must sum to 1 within 1e-6; got 1.4
```

默认严格模式遇到任何非法样本都会停止装载。单配置训练可使用
`--filter-invalid-train`：非法训练样本会从训练批次排除并写入运行 manifest；
非法留出样本或包级结构错误仍会终止，避免评估静默失真。

`validate` 还会输出逐任务、逐划分的样本计数和硬标签分布。

## 学生模型

默认学生模型：

- 字符级词元化，固定长度 48 的整数词元序列
- 词嵌入维度 16，非 PAD 位置均值池化
- 两层全连接 ReLU 隐层，共享表示维度 16
- 两个独立任务头分别输出现象 4 类、步骤 6 类 logits

同一批样本会分别计算两个任务头的独立输出和损失；共享表示梯度由两个任务求和，
但任何任务头都不会复用另一个任务头的输出。全部参数通过手写反向传播和 Adam 更新。

## 损失定义

对固定教师概率 \(p\) 和学生 logits \(z\)：

\[
p_T=\operatorname{softmax}(\log(p)/T),\qquad
q_T=\operatorname{softmax}(z/T)
\]

\[
L_{\text{hard}}=-\frac{1}{N}\sum_i \log q_{i,y_i}
\]

\[
L_{\text{soft}}=\lambda_{\text{soft}}T^2
\operatorname{KL}(p_T\Vert q_T)
\]

\[
L=\sum_t w_t\bigl(L_{\text{hard},t}+L_{\text{soft},t}\bigr)
\]

教师和学生两端均做数值稳定的温度软化与对数软化，KL 使用 log-softmax 计算，并按
\(T^2\) 缩放。低温度、零概率和极端峰值输入会先做有限裁剪并归一化；训练器拒绝任何
NaN/无穷损失或梯度。

默认实验矩阵：

- 温度：`0.5, 1, 2, 4, 8`
- 现象:步骤任务损失权重：`1:1, 1:4, 1:10, 2:0.5`
- 训练轮数：100；批大小：24；学习率：0.005
- 单任务基线：相同学生结构、相同固定种子、相同 CE + \(T^2\)KL 目标，仅激活一个任务

## 指标与推荐

每个运行记录：

- 每轮逐任务的硬损失、KL、缩放后软损失、总损失、梯度范数
- 训练准确率、留出准确率、逐类准确率和混淆矩阵
- 每轮固定样本顺序 SHA-256、数据集 SHA-256、最终参数校验和
- 周期性检查点、每任务最佳检查点、优化器状态和 tokenizer

单任务基线最终留出准确率是增益/遗忘的对照口径：

\[
\text{gain}_t=\text{acc}_{t}^{\text{joint}}-\text{acc}_{t}^{\text{baseline}}
\]

\[
\text{forgetting}_t=\max(0,-\text{gain}_t)
\]

配置选择规则固定为：先要求两任务相对基线退化不超过 1 个百分点；在可行域内最大化
两任务增益下限，其次最大化平均增益，再最小化总遗忘幅度；若均不可行，则选择增益
下限最高者。选择规则、全部候选指标和推荐理由同时写入 `recommendation.json`。

## 本次固定种子结果

默认种子 `20261207` 的结果可在
`artifacts/chemistry-distillation/recommendation.json` 和 `report.md` 中完整追溯：

- 单任务留出准确率：现象 `0.9583`，步骤 `0.7417`
- 自然 1:1 权重、`T=1` 参考配置：现象 `+0.0083`，步骤 `-0.0375`
- 推荐配置 `mt_T2p00_PH1p00_PR10p00`：现象 `0.9792`（`+0.0208`），
  步骤 `0.8250`（`+0.0833`），两任务遗忘均为 `0`

温度诊断结果：

- 软目标平均熵随温度不降：`true`
- 实现的 \(T^2\) 损失缩放随温度不降：`true`
- 初始化处实际 KL logit 梯度范数随温度不降：`false`

因此推荐结论由逐任务留出准确率、遗忘幅度和权重补偿实验支撑，而没有假定实际梯度
范数必然随温度单调。`T=0.5` 自然权重下两任务都出现明显退化；`T=1` 自然权重下则
复现了“现象略升、步骤下降”的任务偏置。将步骤权重提高到 10 后，推荐配置在两个
任务上都恢复为相对基线的正增益。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖：

- 固定种子数据确定性、软标签概率约束和字段路径错误
- 非法训练样本隔离、非法留出样本致命错误
- 独立参考公式比对 CE 与 \(T^2\)KL
- 极低温度/极端教师峰值下损失与梯度有限
- 软目标熵和 \(T^2\) 缩放随温度单调
- 手写反向传播与有限差分梯度一致
- 同种子、同样本顺序的逐轮损失序列与最终参数校验和一致
- 完整矩阵产物、推荐来源、逐任务增益/遗忘公式和检查点回读

## 产物目录

```text
artifacts/chemistry-distillation/
├── dataset.json
├── dataset_summary.json
├── index.json
├── sensitivity.csv
├── sensitivity.json
├── temperature_diagnostics.json
├── imbalance_audit.json
├── recommendation.json
├── report.md
└── runs/
    ├── baseline_phenomenon/
    ├── baseline_procedure/
    └── mt_T.../
        ├── manifest.json
        ├── metrics.json
        ├── summary.json
        ├── tokenizer.json
        └── checkpoints/
```
