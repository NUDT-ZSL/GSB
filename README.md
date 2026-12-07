# 孢粉形态离线判别流程

一套完全离线、可重复核对的湖芯孢粉谱带判别流水线。样本由内置固定种子生成器产生，
无需任何外部数据集；同一份配置重跑，所有同名输出逐字节一致。

## 环境准备

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

依赖：NumPy、scikit-learn（特征编码、PCA、逻辑回归、梯度提升树）、pandas、matplotlib。

## 运行方式

```bash
python3 -m palynology --config config.example.json --output-dir out
```

常用命令行覆盖项：`--seed`、`--n-samples`、`--correlation-strength`。
输出目录若已存在会被整体重建，保证重跑结果稳定。

验收自检（可复现性、相关强度敏感性、指标合理性、同划分三模型对照）：

```bash
python3 scripts/self_check.py --config config.example.json --workdir /tmp/palynology_check
```

## 流程与业务要求对应关系

1. **生成器**（`palynology/generator.py`）：固定种子生成多层样层样本；粒径、纹饰密度、
   外壁厚度按高斯扰动，沟孔数按泊松扰动；类别比例、相关强度、异常/缺失/离群比例均可配置，
   含人工花粉类别与形态异常标签、深度记录。相关结构按形态学配对成块（粒径×外壁厚度、
   沟孔数×纹饰强相关，块间弱相关）。
2. **清洗与编码**（`palynology/preprocessing.py`）：按样层用中位数/MAD 稳健 z 分数剔除极端
   读数并记录判定依据；中位数填补缺失；保留分层稳健归一审计列；对连续列做等频分箱编码，
   输出编码特征表、深度对齐记录与剔除清单。
3. **形态交叉特征**（`palynology/features.py`）：只生成受形态学约束的固定两两配对，编码为
   联合分箱序数特征；先按方差阈值去近常量，再按互信息排序筛低信息列，逐列记录方差、MI 与
   淘汰理由。
4. **低秩 PCA**（`palynology/decomposition.py`）：标准差标准化后 PCA，按累计解释方差阈值与
   载荷稀疏度共同选维，输出载荷表、载荷方向、选维审计、累计方差曲线（SVG 与 PNG）。
5. **双模型融合**（`palynology/modeling.py`）：固定分层留出划分，在同一低秩表示上训练逻辑
   回归与梯度提升树，验证集概率按网格搜索权重加权融合，输出宏平均 F1、逐类别召回、混淆矩阵
   与融合权重（含完整权重网格审计）。类别与异常两个目标共用同一份划分与同一低秩表示。
6. **错分归因**（`palynology/attribution.py`）：对每个错分样本给出偏离最大的形态组合及其
   联合分箱、主成分得分方向、LR/GBDT 概率差与模型分歧程度，可按深度回查形态学依据。

## 输出文件（稳定顺序，前缀编号）

| 文件 | 内容 |
| --- | --- |
| `00_run_config.json` | 本次运行的完整配置快照 |
| `01_generated_measurements.csv` | 生成器原始测量表（含标签、深度、注入缺失/离群） |
| `02_cleaned_imputed_scaled.csv` | 剔除、填补与分层稳健归一后的工作表 |
| `03_encoded_features.csv` / `05_equal_frequency_bin_edges.csv` | 等频分箱编码与分箱边界 |
| `04_depth_alignment.csv` | 逐样本样层深度对齐记录 |
| `06_rejected_outlier_readings.csv` | 被剔除读数与稳健 z 判定依据 |
| `07_cross_feature_screening.csv` / `07_selected_cross_features.csv` | 交叉特征筛选审计与入选清单 |
| `08_cumulative_variance_curve.svg/png` | 累计解释方差曲线 |
| `09_pca_explained_variance.csv` | 各主成分解释方差与累计值 |
| `10_pca_loadings.csv` / `10_pca_loading_directions.csv` | 载荷表与主导成分载荷方向 |
| `11_pca_dimension_audit.csv` / `11_pca_dimension_selection_reason.json` | 选维过程与理由 |
| `12_*` / `13_*` | 三模型对照表、混淆矩阵、融合权重与权重网格 |
| `14_per_sample_predictions.csv` | 逐样本类别/异常结论、PC 得分与概率 |
| `15_*` / `16_*_attribution.csv` | 花粉类别与形态异常错分归因 |
| `17_report.md` | 中文结果汇总报告 |

## 确定性说明

所有随机源（生成器、互信息、分层划分、模型 `random_state`）均由 `seed` 固定；输出采用稳定
排序、固定浮点格式与 UTF-8/LF 行尾，不写入任何时间戳，因此同配置重跑逐字节一致。
