# 孢粉形态离线判别流程结果报告

## 1. 运行配置

- 随机种子: `20240608`
- 样本数 / 样层数: `600` / `5`
- 类别及比例: `{'Pinus': 0.35, 'Quercus': 0.25, 'Artemisia': 0.25, 'Poaceae': 0.15}`
- 相关强度: `0.75`
- 分层留出比例: `0.3`

## 2. 数据清洗与编码

- 测量列: `['grain_size', 'ornament_density', 'exine_thickness', 'colpi_count']`
- 稳健 z 阈值: `3.5`，剔除读数 `77` 条
- 等频分箱数: `7`，交叉候选 `4` 列
- 入选交叉特征: `4` 列

## 3. 入选交叉特征（稳定顺序）

- `grain_size__x__exine_thickness`
- `ornament_density__x__exine_thickness`
- `grain_size__x__colpi_count`
- `colpi_count__x__ornament_density`

## 4. 主成分降维

- 选定低秩维度数 k: `2`
- 维度选择理由: smallest k at/above the cumvar threshold (0.85) whose loading sparsity reaches 0.50; rank is bounded above by the first cumvar-satisfying k=2 to stay low-rank
- 各主成分解释方差与累计解释方差见 `09_pca_explained_variance.csv`
- 载荷方向见 `10_pca_loadings.csv`

## 5. 模型对照（同一划分、同一低秩表示）

### 花粉类别

- `logistic_regression`: macro-F1=0.608140; 召回 Artemisia=0.644444, 召回 Pinus=0.539683, 召回 Poaceae=0.592593, 召回 Quercus=0.688889
- `gradient_boosting`: macro-F1=0.597732; 召回 Artemisia=0.6, 召回 Pinus=0.68254, 召回 Poaceae=0.37037, 召回 Quercus=0.733333
- `fused`: macro-F1=0.648922; 召回 Artemisia=0.6, 召回 Pinus=0.650794, 召回 Poaceae=0.555556, 召回 Quercus=0.777778
- 融合权重 P(LR)=0.60, P(GBDT)=0.40

### 形态异常

- `logistic_regression`: macro-F1=0.488968; 召回 0=0.596386, 召回 1=0.785714
- `gradient_boosting`: macro-F1=0.527273; 召回 0=0.915663, 召回 1=0.142857
- `fused`: macro-F1=0.568733; 召回 0=0.861446, 召回 1=0.357143
- 融合权重 P(LR)=0.80, P(GBDT)=0.20

## 6. 错分归因

- 花粉类别错分样本: `62` 条，见 `15_pollen_misclassification_attribution.csv`
- 形态异常错分样本: `32` 条，见 `16_anomaly_misclassification_attribution.csv`
- 每条归因包含偏离形态组合、主成分得分方向与 LR/GBDT 概率差。

## 7. 可复现性

- 所有随机过程固定 `seed`；输出文件采用稳定排序与固定浮点格式。
- 同配置重跑同名文件逐字节一致，可按 `sample_id` 与 `depth_m` 回查。
