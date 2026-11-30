# 运动传感器动作与质量可解释分析

这是一个可在 Linux/WSL Ubuntu 本地重复运行的分析项目。它把「动作类别识别」和「质量等级评定」放在同一条可审计流水线中，并输出特征筛选依据、双重要性排序、逻辑回归基线及验证集错分归因。

## 1. 环境

```bash
cd /home/liang/feedback/uid42a8691e-default-637
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

主要依赖为 `scikit-learn`、`NumPy`、`SciPy`，数据读写使用 `pandas`。项目已在 Python 3.14、NumPy 2.5、SciPy 1.18、scikit-learn 1.9 下完整运行。

## 2. 快速运行

生成固定种子的本地样本：

```bash
python -m athlete_analysis.generate \
  --config configs/sample_default.json \
  --output data/sample.csv \
  --seed 42 \
  --n-records 900 \
  --n-athletes 30
```

执行完整分析：

```bash
python -m athlete_analysis.pipeline \
  --data data/sample.csv \
  --output-dir outputs/analysis \
  --config configs/analysis.json \
  --seed 42 \
  --test-size 0.25
```

检查特征口径轻微变化时的结论：

```bash
python -m athlete_analysis.generate \
  --config configs/sample_shifted.json \
  --output data/sample_shifted.csv \
  --seed 42

python -m athlete_analysis.pipeline \
  --data data/sample_shifted.csv \
  --output-dir outputs/analysis_shifted \
  --config configs/analysis.json \
  --seed 42 \
  --test-size 0.25

python -m athlete_analysis.compare \
  --run-a outputs/analysis \
  --run-b outputs/analysis_shifted \
  --output outputs/profile_comparison.json
```

`shifted` 样本对部分传感器统计量做了约 2.5% 的乘性校准漂移和 1.2% 的逐记录扰动，标签与运动员分组保持不变。`compare` 输出入选特征集合的 Jaccard 重合度、动作/质量宏 F1 差值及 `conclusion_consistent` 判定；默认容差为特征集合 Jaccard `>=0.8`、宏 F1 绝对差 `<=0.05`。

## 3. 项目结构

```text
athlete_analysis/
  generate.py       # 固定种子样本生成与异常注入
  data.py           # 数值清洗、类别编码、稀有合并、交叉特征、左右派生特征
  splitting.py      # 按运动员分组的分层留出与分组折外切分
  selection.py      # 方差、互信息、重采样稳定性、相关性簇去重
  modeling.py       # RF/GB/LR、双阶段质量模型、指标、双重要性
  attribution.py    # 错分阶段归因、关键特征偏离、可疑质量标注
  pipeline.py       # 命令行入口与结构化结果输出
configs/            # 样本与分析配置
tests/              # 端到端与可复现性测试
```

也可直接运行 `python -m athlete_analysis --data ...`，该入口等价于分析流水线。

## 4. 特征工程口径

### 4.1 数值与文本字段

- 未显式指定时，自动识别数值传感器列；`record_id`、`athlete_id`、标签、注入异常审计列等不会入模。
- 数值列先执行非数值/缺失/无穷值修正，再用训练集的中位数填补，并按训练集 0.5% 与 99.5% 分位数缩尾。
- 文本类别列自动识别；默认样本中的动作子类型 `action_subtype` 与场地 `venue` 都编码。
- 文本缺失值形成 `__MISSING__` 水平；未知验证水平映射到 `__RARE__`（若训练集存在），否则该组哑变量全为 0。

### 4.2 稀有类别边界

类别水平满足以下任一条件即并入 `__RARE__`：

- 训练集频数 `< rare_min_count`，默认 5；
- 训练集频率 `< rare_min_frequency`，默认 0.02。

每个类别保留频数最高的至多 `max_category_levels=12` 个水平，其余并入 `__RARE__`。哑变量编码采用“按水平排序后丢弃第一个水平”的规则，避免完全共线；`__RARE__` 与 `__MISSING__` 水平会单独保留。

### 4.3 两两交叉

- 只对文本类别列做两两交叉，每个交叉先做同样的稀有合并，再按“稀有合并后的实际水平数”控制维度。
- 默认最多 `max_cross_pairs=2` 个交叉，单个交叉的稀有合并后水平数不得超过 `max_cross_cardinality=24`。
- 组合优先级：同时涉及子类型与场地的组合优先，其次按交叉后的水平数升序；超限组合会写入 `dataset_summary.json` 的 `cross_pair_rules.skipped_pairs`。
- 默认样本生成 `action_subtype × venue`。特征名称、原始列、编码水平及丢弃参考水平都在 `feature_selection.csv` 与 `dataset_summary.json` 中可查。

### 4.4 左右肢派生特征

自动识别 `left_* / right_*`、`l_* / r_*`、`左* / 右*` 等同后缀配对。对每一对左右肢统计量构造：

```text
sym_<suffix>_symmetry = 1 - |L - R| / (|L| + |R| + 1e-9)
sym_<suffix>_imbalance = (L - R) / (|L| + |R| + 1e-9)
```

前者表示对称程度，后者保留左右方向的不平衡。原始左右特征、对称度和不平衡度同时进入候选集；若它们高度相关，后续相关性簇只保留一个代表，避免同一信息被重复计权。每个配对的相关系数、派生特征去留和代表特征记录在 `left_right_redundancy_audit.json`。

## 5. 特征筛选

筛选完全在训练集上拟合，验证集不参与选择。顺序如下：

1. **方差阈值**：剔除训练集方差 `<= variance_threshold`（默认 `1e-10`）的近似常量特征。
2. **互信息初筛**：分别计算对动作、质量的互信息；两者各自按最大值归一化后等权平均，保留前 `mi_top_k`（默认 24）。
3. **重采样稳定性复核**：在训练集内按 `action_label|quality_label` 分层做 `stability_repeats` 次、每次 `stability_subsample=0.8` 的子采样；每轮重新计算互信息并取前 `stability_top_fraction=65%`；入选频率 `>= stability_threshold=0.6` 才通过。
4. **相关性簇去重**：对通过稳定性的特征计算 `|Spearman r|`，阈值为 `correlation_threshold=0.9`。相关图中的一个连通簇只保留一个代表，代表按“稳定性频率、互信息、特征名”排序选择。

`feature_selection.csv` 对每个特征输出：

- `status`：`selected` 或 `rejected`；
- `stage`：`variance`、`mutual_information`、`stability`、`correlation` 或 `final`；
- `reason_code` / `reason`：可程序读取的剔除原因与中文说明；
- `mi_action`、`mi_quality`、`mi_score`、`selection_frequency`、`correlated_with`。

同一随机种子下，筛选顺序、入选清单、剔除依据和哈希均可逐项复现。

## 6. 分组切分与模型

### 6.1 运动员分组留出

先以 `action_label|quality_label` 为分层变量，使用 `StratifiedGroupKFold` 生成候选折；在接近 `1/test_size` 的若干折数中，选择“类别覆盖惩罚 + 验证集比例偏差”最小的折。程序会校验训练/验证运动员分组交集必须为空，并把实际切分比例、分组数、折号写入 `split_manifest.json`。

### 6.2 动作分类

同时训练：

- `RandomForestClassifier`
- `GradientBoostingClassifier`
- 逻辑回归基线 `StandardScaler + LogisticRegression`

三者使用完全相同的训练/验证记录和最终入选特征。输出宏平均 F1、加权 F1、准确率、平衡准确率、逐类别 precision/recall/F1/support 和混淆矩阵。默认以随机森林作为后续质量阶段和重要性分析的主模型，可用 `--primary-action-model gradient_boosting` 切换。

### 6.3 质量等级与动作类别的关系

质量等级采用**动作条件化两阶段模型**：

1. 用分组交叉在训练集内部生成折外动作预测（OOF）；
2. 质量模型输入“入选传感器特征 + 折外动作预测 one-hot”；
3. 验证时使用动作模型的最终预测 one-hot，再判定质量等级。

这样训练阶段不会用真实动作标签造成标签泄漏，推理阶段又显式把“这是什么动作”作为质量判定的上下文。质量指标同时给出：

- 合并所有动作后的跨类别 pooled 宏 F1、加权 F1 和逐质量类别指标；
- 按真实动作切片的逐动作质量宏 F1、准确率和逐类别召回率；
- `unweighted_mean_action_macro_f1`：先在各动作内计算质量宏 F1，再对动作等权平均。

逻辑回归质量基线使用相同结构，即其自身的 OOF 动作预测 + 同一特征集和同一验证切分。

## 7. 特征重要性

对动作随机森林、动作梯度提升树、动作逻辑回归参考模型和质量随机森林输出：

- 基于不纯度的特征重要性；逻辑回归参考模型使用标准化系数绝对值；
- 基于验证集单特征置换、以宏 F1 为评分的置换重要性；
- 两种排序的 Spearman 秩相关；
- 排名差异较大的特征及解释。

结果在 `feature_importance_all.csv`、`feature_importance_action.csv`、`feature_importance_quality.csv` 和 `importance_comparison.json` 中。质量模型中 `action_context__*` 特征表示动作条件上下文，它与传感器特征的重要性占比会单独汇总。

## 8. 错分归因与可疑标注

对每条验证记录保存动作正确性、质量正确性和预测概率。错分阶段定义为：

- `action_category`：仅动作错；
- `quality_grade`：仅质量错；
- `both_action_and_quality`：动作与质量均错，质量错误可能被错误的动作路由放大。

每条错分记录包含：

- 真实/预测动作、真实/预测质量；
- 动作和质量各自置换重要性排名靠前的关键特征偏离（训练均值、训练标准差、z 分数、方向）；
- 文本子类型、场地等原始上下文；
- 可疑标注判定字段。

可疑质量标注规则：在同一 `athlete_id + action_label` 分组内做留一比较，要求其余同组记录至少 3 条，并同时满足：

```text
grade_gap_vs_peer_median >= 2
peer_better_fraction >= 0.85
robust_z >= 1.5
```

其中质量序数值越小越好。输出字段包括 `peer_count`、`peer_median_quality_ordinal`、`peer_mad`、`grade_gap_vs_peer_median`、`peer_better_fraction`、`robust_z`、`suspicion_score`、`suspicion_rule`。候选结果在 `suspicious_label_candidates.csv`，全量审计在 `suspicious_labels.csv`。该标记仅表示建议复核，程序不会自动删除训练标签。样本生成器的 `injected_anomaly` 列只用于事后审计，不入模。

## 9. 输出文件

| 文件 | 内容 |
| --- | --- |
| `dataset_summary.json` | 数据规模、类别计数、字段识别、编码/交叉/稀有规则、行级异常审计 |
| `split_manifest.json` | 分组分层切分参数、实际比例、分组重叠校验 |
| `split_assignment.csv` | 每条记录的 train/test 归属 |
| `feature_selection.json/.csv` | 最终入选清单与所有候选特征的剔除依据 |
| `selected_features.csv` | 仅最终入选特征及来源说明 |
| `left_right_redundancy_audit.json` | 左右肢配对、派生特征、相关簇与去留决策 |
| `action_metrics.json/.csv` | RF、GB、LR 动作指标与混淆矩阵 |
| `quality_metrics.json/.csv` | 动作条件化质量模型、逐质量类别和逐动作切片 |
| `quality_per_action.csv` | 按真实动作的质量结果汇总 |
| `model_metrics.json` | 动作与质量的合并指标文件 |
| `baseline_comparison.json` | 集成模型与逻辑回归基线在同一划分上的差异 |
| `feature_importance_all.csv` | 所有模型、动作/质量、双重要性长表 |
| `importance_comparison.json` | 双重要性秩相关、显著不一致特征与解释 |
| `validation_predictions.csv` | 验证集逐条真实/预测标签、正确性和概率 |
| `error_attribution.csv/.json` | 错分阶段、关键特征偏离、可疑标注字段与汇总 |
| `suspicious_labels.csv` | 全量可疑标注审计 |
| `suspicious_label_candidates.csv` | 通过可疑判定阈值的候选记录 |
| `analysis_results.json` | 核心结论摘要 |
| `reproducibility.json` | 输入哈希、特征清单哈希、切分哈希、指标哈希、依赖版本 |
| `run_manifest.json` | CLI 参数、有效配置、样本元数据与复现信息 |

`reproducibility.json` 同时给出保留顺序的 `selected_features_sha256` 和与顺序无关的 `selected_feature_set_sha256`。CSV 浮点数统一保留 8 位小数；JSON 浮点数统一保留 6 位小数。程序不使用时间戳或随机目录作为结果字段，`n_jobs=1`，固定随机种子，因此重复执行可得到一致指标与特征清单。

## 10. 样本生成配置

`configs/sample_default.json` 支持：

- `n_records`、`n_athletes`；
- `ambiguous_action_rate`：动作传感器模式混合比例，用于制造可解释的动作混淆；
- `profile.scale_multiplier`、`profile.noise_sd`、`profile.feature_multipliers`：特征口径漂移；
- `anomalies.quality_label_lowering`：质量标签被下调到最低等级的比例；
- `anomalies.missing_numeric`、`extreme_numeric`、`unknown_category`、`non_numeric_text`：异常输入比例。

异常注入内容记录在样本侧车文件 `<样本>.meta.json` 和 `injected_anomaly` 列中；分析程序不会把这些审计字段作为模型特征。

## 11. 测试

```bash
python -m unittest discover -s tests -v
```

测试覆盖样本生成确定性、完整流水线落盘、同种子指标/特征哈希一致性、运动员分组无泄漏、每个被剔除特征均有原因、错分阶段编码合法。
