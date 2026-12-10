# 输入、输出与验收契约

## 样本文件

样本文件为 UTF-8、无表头、制表符分隔，每行恰好 7 个字段：

| 列 | 字段 | 说明 |
|---:|---|---|
| 1 | `label` | 非负整数标记类别，必须小于初始参数中的类别数 |
| 2 | `length` | 触点序列声明长度，`0 <= length <= 256` |
| 3 | `indices` | 逗号或空白分隔的触点索引；空序列留空；项数必须等于 `length` |
| 4 | `mask` | 与序列等长的 `0/1` 位串，或逗号/空白分隔的 `0/1` 列表 |
| 5 | `tail_padding` | 尾部补齐长度，`0 <= tail_padding <= length`；最后 `tail_padding` 个掩码必须全为 0 |
| 6 | `order_number` | 采集顺序号，允许重复 |
| 7 | `weight` | 有限非负样本权重 |

解析错误会抛出带行号的 `SampleFormatError`，CLI 以中文错误信息和退出码 2 结束，不会跳过或补零后继续。

本仓库生成器的规范数据位于：

- `data/edge/samples.tsv`：23 条边界记录；
- `data/base/samples.tsv`：3000 条基准记录；
- `data/triple/samples.tsv`：9000 条三倍档记录，前 3000 行与基准文件完全一致，后 6000 行为三倍长度分布新增记录。

三个目录均含 `initial_parameters.pt`，根目录另有共享初始检查点。检查点包含：

- `parameters.embedding.weight`：形状 `[V, D]`；
- `parameters.classifier.weight`：形状 `[C, D]`；
- `parameters.classifier.bias`：形状 `[C]`；
- `optimizer.state_dict`：Adam 初态、超参数与已完成步数；
- `config`：掩码均值池化与全局权重交叉熵口径。

## 训练数学口径

对记录 `i`，令有效位置集合为 `M_i`，有效触点数 `k_i = |M_i|`：

```text
pooled_i = mean(E[indices[i, j]]) for j in M_i, k_i > 0
pooled_i = 0, k_i = 0
logits_i = W_classifier @ pooled_i + b
loss_i = cross_entropy(logits_i, label_i)
L = sum_i(weight_i * loss_i) / sum_i(weight_i)
```

每个有效触点位置对其嵌入行的单元素梯度贡献相同：

```text
delta_embedding_hit_i = (weight_i / sum(weight)) * (W_classifier^T (softmax(logits_i) - onehot(label_i))) / k_i
```

同一记录内重复索引按出现次数累计；同一索引跨记录的贡献按 `(记录号, 索引)` 规范排序后归并，
因此微批次宽度、乱序种子、分片顺序和累积窗口长度不改变最终梯度字节。

窄微批次和累积窗口只决定调度、归属与账目边界；一轮训练始终使用同一份初始参数计算全部记录梯度，
最后执行一次 Adam 更新。不会在窗口中间用更新后的参数继续计算，从而保证与“同初始参数整批一次”等价。

零有效触点记录使用零向量池化：其嵌入行贡献为零，但分类层偏置和权重仍接收该记录的类别损失梯度。
输出中的 `disposition` 明确区分：

- `ACTIVE_EMBEDDING_AND_CLASSIFIER`
- `EMPTY_SEQUENCE_CLASSIFIER_ONLY`
- `WHOLE_PADDING_CLASSIFIER_ONLY`
- `ZERO_VALID_CLASSIFIER_ONLY`
- `WEIGHT_ZERO_NOT_PARTICIPATING`

## 输出文件

每次训练写入输出目录：

- `gradients.npz`：`embedding_weight`、`classifier_weight`、`classifier_bias`；
- `updated_parameters.npz`：Adam 更新后的三组参数；
- `optimizer_state.npz`：三组参数的 `momentum::*`、`variance::*` 和 `step`；
- `record_accounting.csv`：逐记录有效触点计权、尾部补齐占用、零梯度贡献列、窗口/微批次和处置状态；
- `record_disposition.csv`：记录编号到处置状态的业务对应表；
- `window_ledger.csv`：每个累积窗口的记录集合、计数和计权汇总；
- `record_index_attribution.csv`：逐 `(记录, 触点索引)` 的出现次数、窗口、类别与贡献范数；
- `loss_sequence.csv` 与 `loss_sequence.npz`：源记录顺序的逐记录损失；
- `run_report.json`：配置、摘要、张量哈希、耗时、RSS、审计和参考比对结果。

## 常用命令

```bash
python -m haptic_train.generate --out data
bash scripts/generate_data.sh

python -m haptic_train train \
  --samples data/base/samples.tsv \
  --init data/base/initial_parameters.pt \
  --reference data/base/reference \
  --out artifacts/run-base \
  --microbatch-size 16 \
  --accumulation-window-records 64 \
  --order shuffle --seed 303

python -m haptic_train.acceptance --out artifacts/haptic-acceptance
bash scripts/run_acceptance.sh
```

验收器遍历六组档位，逐张量比较梯度、动量、方差和更新参数，检查跨档位哈希完全一致、
逐记录计权相对偏差不超过 `1e-6`、补齐贡献恒零、每条记录只属于一个窗口，并测量 p95 与峰值 RSS。
