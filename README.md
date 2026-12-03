# 公众科学观测判定与专家复核工作台

本工作台完全离线运行，用固定种子观测样本完成类别判定、置信度估计、专家复核排序、
复核回写、增量更新和全量重训对照。命令行入口为：

```bash
python -m observatory.run
```

## 快速开始

环境要求 Python 3.10+。本仓库附带 Linux x86_64 / Python 3.14 的
`local_wheelhouse`，可完全离线安装：

```bash
python -m pip install --no-index --find-links local_wheelhouse -r requirements.txt
python -m observatory.run pipeline
```

一键流水线会依次执行：

1. 生成 `data/observations.csv` 和演示复核文件 `data/demo_reviews.csv`；
2. 训练、评估并持久化编码映射、分类器与未派发队列；
3. 回写 6 条专家复核，执行增量更新、全量对照并重排队列。

输出摘要以 JSON 写到标准输出，主要文件：

- `reports/training_report.json`：全量训练、筛选、站点分层验证和初始队列；
- `reports/incremental_report.json`：复核回写、受影响行重编码、增量/全量对照；
- `reports/queue.csv`：当前待派发复核队列及逐条理由；
- `reports/confusion_matrix_*.csv`、`reports/per_class_metrics_*.csv`；
- `reports/feature_selection_*.json`、`reports/eliminated_features_*.csv`；
- `state/state.json`、`state/encoder.pkl`、`state/classifier.pkl`、
  `state/queue.csv`、`state/encoding_mapping.csv`。

## 分步命令

```bash
# 只创建 data/state/reports
python -m observatory.run init

# 生成固定种子样本
python -m observatory.run generate --seed 20261204 --n-observations 420

# 训练并持久化
python -m observatory.run train --data data/observations.csv --config config/default.json

# 重启后直接读取已持久化队列
python -m observatory.run queue --limit 20
python -m observatory.run status

# 回写复核并执行增量更新 + 全量对照
python -m observatory.run review \
  --reviews data/demo_reviews.csv \
  --data data/observations.csv \
  --config config/default.json
```

`review` 文件至少需要 `observation_id` 与 `expert_label`。可选 `reviewer`、`notes`；
若专家同时修正原始元数据或数值特征，也可直接提供 `station`、`label_source`、
`device_type` 或数值特征列。仅标签复核时只重算受影响观测；数值修正会改变全局分位
边界，因此为保证统一矩阵一致，会在报告中明确扩大为全行重编码。

## 方法与结构

- 数值特征：17 个颜色直方图、纹理、边缘和形状统计字段，做经验分位变换并保留分位区间。
- 类别编码：标注来源、站点、设备类型先做别名归一，再做 one-hot。
- 受限交叉：6 个数值区间分别与 3 个元数据字段交叉，并保留两组受限类别对交叉。
- 分歧派生：从多名志愿者标注计算多数类别、一致比例、平票、分歧标记与分歧度，
  全部进入统一特征矩阵。
- 初筛：方差阈值淘汰近常量列，互信息按类别排序。
- 稳定性：交叉候选在固定种子的重复分层子采样中统计互信息入选频率，
  低于阈值的交叉列以 `unstable_cross` 淘汰。
- 分类器：`RandomForestClassifier` 与 `GradientBoostingClassifier` 平均类别概率；
  按站点内部类别分层留出验证。
- 稀疏类别：验证支持数低于 `min_class_eval_support` 的类别不进入宏平均 F1 和召回
  评估，但仍保留在混淆矩阵中，并写出排除原因。
- 复核排序：冲突标注为最高优先层；层内综合集成概率熵、两个基学习器的概率分歧、
  置信度和特征空间离最近类中心代表性风险。每条队列项都带 `review_reason` 和
  `reason_codes`。

所有随机过程使用配置中的 `seed`，模型使用单线程并固定随机状态。相同数据与配置下，
数据文件、报告、映射表和队列内容可重复得到相同结果；序列化 pickle 的内部字节顺序
可能因对象容器布局不同而不作为一致性依据。

## 数据与状态

样本字段包括：

- 标识与元数据：`observation_id`、`uploaded_at`、`label_source`、`station`、`device_type`；
- 数值特征：`hist_*`、`texture_*`、`edge_density`、`shape_*`；
- 标注：`annotation_1` 至 `annotation_3`、`disagreement_flag`、`disagreement_record`；
- 当前类别：`label`；复核后增加 `reviewed`、`expert_label`、`expert_reviewer`、
  `expert_notes`。

坏行不会静默吞掉：数据报告保留行号、观测编号和业务码。缺少必需列等全局问题会使命令
失败；可跳过的坏行会在完成报告中列出。错误统一写到
`reports/error_report.json`，常见业务码：

| 业务码 | 含义 |
| --- | --- |
| `CFG_001` / `CFG_002` / `CFG_003` | 配置文件缺失、取值非法、未知字段 |
| `DATA_001` / `DATA_002` / `DATA_006` | 数据缺失、缺列、无可用记录 |
| `DATA_101` 至 `DATA_106` | 行级编号、重复、数值、类别、标注问题 |
| `REV_001` 至 `REV_105` | 复核文件与复核行问题 |
| `STATE_001` 至 `STATE_004` | 状态缺失、损坏、版本或种子不一致 |
| `MODEL_001` / `MODEL_002` | 训练类别不足、筛选后无特征 |
| `SYS_001` | 未预期系统错误 |

## 验收核对

```bash
python -m pytest -q

# 两次完整运行后对比业务产物
python -m observatory.run pipeline
cp -r reports /tmp/reports-first
python -m observatory.run pipeline
diff -ru /tmp/reports-first reports
```

预期结果为：逐类别混淆矩阵、队列 CSV、筛选报告和增量对照 JSON 无差异；
`reports/incremental_report.json` 中可核对：

- `comparison.features`：增量与全量重训入选特征、交叉列、Jaccard 和差异项；
- `comparison.queue`：共同未复核观测的排名相关系数、平均/最大名次差、前 K 重合与顺序；
- `comparison.metrics`：两种路径的宏平均 F1 差异；
- `affected_recompute`：受影响观测、重编码范围与分位边界刷新记录。
