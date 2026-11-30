# 演示数据说明

本目录数据用于离线验收流水线，不代表真实湿实验活性。

- `candidate_library.csv`：待筛选候选，含盐形式、芳香/Kekulé、互变异构、
  非法 SMILES、空 SMILES 和超分子量记录。
- `labeled_set.csv`：60 个带 `split` 的合成标注分子。
- `validation_library.csv`：独立人工构造校验集。
- `manifest.json`：数据说明与划分统计。

目标值由固定的物化性质线性代理公式加确定性小扰动生成；
验收重点是规范化、建模、误差和排序逻辑，而非真实生物活性。
