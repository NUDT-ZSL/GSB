# 小区水表字符识别与异常用水统一分析

本项目在本地完成一条可重跑的确定性流程：生成带污渍/反光的表盘字符样本与历史用水序列，提取 HOG 特征，训练共享核多类别高斯过程分类器，拟合含长期趋势与日周期的 GP 回归，融合字符与流量不确定性，输出逐表报告、复核清单和可按表计编号回看的批次存根。

实现只依赖 Python 3 与 NumPy，不需要真实表盘图像、GPU 或外部数据源。

## 快速开始

```bash
cd /home/liang/feedback/uid42a8691e-default-743

python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt

# 固定种子生成 16 只表并完成分析
python3 -m water_meter run --seed 2026 --meters 16

# 追加到 20 只表；前 16 只表的分数保持不变，复核排名按新增样本重新计算
python3 -m water_meter run --seed 2026 --meters 20

# 回看某只表的历次批次结果
python3 -m water_meter history --meter-id MTR-0003

# 查看批次摘要、评估指标与追加对比
python3 -m water_meter show-batch --batch-id <batch_id>
```

默认输出：

```text
data/                         确定性样本语料
  characters.npz              训练字符图 + 每表表盘图
  annotations.json            表计编号、字符位置、bbox、图像索引
  ledger.csv                  表计型号与安装位置台账
  usage.csv                   逐小时历史用水量
  ground_truth.json           已知字符、漏水注入事件、故障表清单
  meta.json                   种子、样本划分和数据集指纹

results/
  features/<dataset_id>.csv   带 meter_id/position 的规范化 HOG 特征表
  batches/<batch_id>/
    report.json               完整识别与异常报告
    review_queue.csv          现场复核清单
    character_probabilities.csv
  store.jsonl                 逐表逐批次结果存根
  manifest.jsonl              批次索引、重跑/追加对比
```

## 方法

### 1. 确定性样本

`water_meter.generator` 使用独立随机流按表计规格生成：

- 720 个类别不均衡的字符训练样本；
- 每只表 5 位表盘字符区域，标注 `bbox` 和字符位置；
- 14 天逐小时用水量，前 240 小时用于拟合，随后 96 小时用于评估，再预测未来 24 小时；
- 按索引确定性注入漏水事件（表计编号、起始小时、幅值保存在 `ground_truth.json`）；
- 对故障表的前两位字符注入混合字符与强污渍，用于制造真实低置信度样本。

同一个 `seed + meters + hours + leak-start` 会得到完全相同的语义数据与数据集指纹。追加表计不会改变已有表计的数据。

### 2. HOG 特征

`water_meter.features` 将每个标注区域：

1. 双线性缩放到 48 x 48；
2. 减去裁剪区域均值，消除整体亮度偏移；
3. 计算梯度方向直方图（8 x 8 cell、2 x 2 block、9 bins）；
4. 做 L2-Hys 块归一化，抑制污渍和反光造成的局部对比度变化。

输出 `results/features/<dataset_id>.csv`，每行包含 `meter_id`、`position`、`bbox`、`split` 和 `hog_000...`。

### 3. 字符 GP 分类

`SharedKernelGPClassifier` 使用 one-vs-rest Laplace 近似 GP 分类，所有 10 个二分类器共享同一个 RBF 核长度尺度和信号方差。为处理类别不均衡，每个二分类器使用确定性的类别平衡子集，并通过训练集边际似然选择共享核参数。

每个字符输出：

- 完整 10 类概率向量；
- `credible_interval`：达到 `confidence_mass`（默认 90%）概率质量的最短连续数字区间；
- `credible_set`：按概率质量累计的类别集合；
- 预测熵、最大概率；
- `low_confidence` 标记：最大概率低于 0.60 或熵超过 0.75 x log(10)。

多类概率由二分类 GP logits 经确定性温度缩放后的 softmax 得到，温度也记录在 `report.json` 的 `classifier` 中。

### 4. 用水量 GP 回归

`WaterUsageGP` 使用：

- 线性长期均值趋势；
- rational-quadratic 长期协方差；
- 24 小时 exp-sine-squared 周期协方差；
- 观测噪声项。

超参数按分组坐标搜索确定，记录在每个表的 `usage.kernel_params`、`usage.marginal_log_likelihood` 和 `usage.optimization_trace`。预测区间包含观测噪声，默认覆盖率 95%。当同一表计的序列追加更多时刻后，拟合窗会从至少 240 小时扩展到最新 96 小时评估窗之前，重新估计核超参数、边际似然和预测区间。

### 5. 不确定性与异常评分

对每只表：

```text
character_confidence = mean(max_class_probability)
readout_uncertainty  = min(1, readout_std / (0.25 * full_reading_span))
meter_credibility    = character_confidence
                       * (1 - readout_uncertainty)
                       * (1 - 0.25 * low_character_ratio)

flow_score    = 0.75 * outside_ratio + 0.25 * mean_exceeded_margin
anomaly_score = clip(0.65 * flow_score + 0.35 * (1 - meter_credibility), 0, 1)
review_priority = 0.60 * anomaly_score + 0.40 * (1 - meter_credibility)
```

`outside_ratio` 是评估窗内观测值超出 95% 预测区间的比例。默认判定规则：

- `anomaly_score < review_threshold`：正常；
- 流量证据达到 `leak_flow_threshold` 且可信度达到 `reliable_credit_threshold`：可疑漏水；
- 可信度低于 `fault_credit_threshold`：疑似计量故障；
- 流量证据高但可信度不足：疑似计量故障；
- 其余：正常。

所有阈值均可用 CLI 参数覆盖：

```bash
python3 -m water_meter analyze \
  --review-threshold 0.30 \
  --leak-flow-threshold 0.25 \
  --reliable-credit-threshold 0.60 \
  --fault-credit-threshold 0.20
```

每只表报告中的 `threshold_evaluation` 会明确列出每个阈值比较结果，`main_trigger` 给出主要触发依据。

### 6. 复核排序

`report.json` 中：

- `meters`：全部已处理表，含逐字符概率、整表读数分布、可信度、评分、状态和 `review_rank`；
- `review_queue`：只保留需要现场复核的表，按 `review_priority`、`anomaly_score`、`outside_ratio` 和表计编号确定性排序；
- `meter_ranking`：全部表计的联合排序。

## 存根与业务错误码

`results/store.jsonl` 每次运行按表追加一条存根，包含：

- 批次、表计编号和复核排名；
- 整表读数、置信区间；
- 每字符完整概率向量；
- 表计可信度、异常评分、区间外比例和状态。

`history --meter-id` 会扫描所有批次。读取时会重新校验每个字符概率向量，非法记录不会被静默接受。常用错误码：

| 错误码 | 含义 |
| --- | --- |
| `E_MISSING_CHARACTER` | 字符标注缺失、特征缺失或字符数量不匹配；跳过该表 |
| `E_INVALID_PROBABILITY` | 概率向量缺类、含 NaN、越界或和不为 1；跳过该表 |
| `E_MISSING_USAGE` | 缺少用水序列；跳过该表 |
| `E_INSUFFICIENT_USAGE` | 用水序列不足以拟合和评估；跳过该表 |
| `E_INVALID_READING` | 整表读数概率分布无效 |
| `E_MODEL_ERROR` | 该表分析时的其他模型错误 |
| `E_METER_NOT_FOUND` | 历史存根中没有该表 |

单表错误写入报告和存根的 `errors` 中，批内其他表继续处理。

## 可复现性与追加对比

- 数据集指纹 `dataset_id` 由字符图、标注、台账和用水序列的语义内容哈希得到；
- `batch_id` 由 `dataset_id + 完整配置 + 模型版本` 哈希得到；
- `analysis_config_id` 单独记录核、阈值和预测窗口配置，仅与同口径批次比较；
- 相同输入重跑得到相同 `dataset_id`、`batch_id`、概率、区间、评分和排序；
- 追加表计后，前序表的字符与流量模型各自独立，分数保持一致；联合复核排名可能因新增表而变化；
- `manifest.jsonl` 的 `comparison` 记录公共表分数变化、新增表和排名变化。

## 验收测试

```bash
python3 -m unittest discover -s tests -v
```

测试覆盖：

- 固定种子生成与特征表可复现；
- 字符概率向量合法性、置信区间质量和已知字符一致率；
- 整表读数区间覆盖真实读数；
- 注入漏水表与正常表的区间外比例差异；
- 漏水/故障召回与存根回看；
- 同一序列增长后回归边际似然与预测区间会更新；
- 重跑报告完全一致；
- 追加表计后公共表分数不变、排名变化可对比；
- 字符缺失跳过与非法概率向量错误码。

当前默认种子的 16 表示例指标：

```text
character accuracy               0.9750
whole-readout interval coverage  1.0000
leak recall                      1.0000
fault recall                     1.0000
normal specificity               1.0000
leak outside-ratio mean          0.6597
normal outside-ratio mean        0.0161
```
