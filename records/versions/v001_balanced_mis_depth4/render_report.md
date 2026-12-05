# 渲染核验报告

- 渲染记录版本: `v001_balanced_mis_depth4`
- 固定种子: `20261206`
- 分辨率/总采样: `48x32`, 4 轮 x 8 样本/轮
- 追踪深度: `4`
- 采样占比: `{'bsdf': 0.45, 'light': 0.35, 'cosine': 0.2}`

## 结论

- 业务判定: **ACCEPT_FOR_EXHIBITION**
- 可用于展陈: **True**
- 推荐版本: `v001_balanced_mis_depth4`

## 真值与收敛

- 主渲染对解析参考亮度 NMAE: `0.139204`
- 主渲染对独立参考路径追踪 NMAE: `0.138075`
- 独立参考对解析参考 NMAE: `0.148291`
- 方差偏差均值: `0.00314791`
- 收敛误差比(末预算/首预算): `0.7380`
- 对数收敛斜率: `-0.1462`
- 收敛判定: `True`

## 焦散亮斑

- `water_reflection_caustic`: 区域 1 个, 默认命中 3815, 高密度参考命中 7661, 平均峰值误差 0.03197147920505769
- `glass_refraction_caustic`: 区域 1 个, 默认命中 7058, 高密度参考命中 14242, 平均峰值误差 0.04878039968366514

## 对照场景方差

- 对照场景A：仅镜面反射: 最差单策略 `light` ROI 方差 0.054597; MIS 方差 6.97832e-05; 对最差单策略下降 99.87%
- 对照场景B：仅漫反射: 最差单策略 `bsdf` ROI 方差 0.0174231; MIS 方差 0.000157593; 对最差单策略下降 99.10%
- 对照场景C：小立体角光源焦散: 最差单策略 `bsdf` ROI 方差 8.85331e-05; MIS 方差 8.85331e-05; 对最差单策略下降 0.00%

## 复核入口

- `python run_render_check.py replay --version v001_balanced_mis_depth4`
- `python run_render_check.py compare --a v001_balanced_mis_depth4 --b <other_version>`
- 权重明细: `mis_weight_records.csv`
- 不可信像素: `untrustworthy_pixels.csv`
- 区域误差: `region_metrics.csv`
- 收敛明细: `convergence.csv`
