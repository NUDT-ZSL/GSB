# 渲染核验报告

- 渲染记录版本: `v002_bsdf_heavy_depth2`
- 固定种子: `20261206`
- 分辨率/总采样: `48x32`, 4 轮 x 8 样本/轮
- 追踪深度: `2`
- 采样占比: `{'bsdf': 0.8, 'light': 0.12, 'cosine': 0.08}`

## 结论

- 业务判定: **REVIEW_BEFORE_EXHIBITION**
- 可用于展陈: **False**
- 推荐版本: `需要调整采样占比/深度后重渲`

## 真值与收敛

- 主渲染对解析参考亮度 NMAE: `0.130250`
- 主渲染对独立参考路径追踪 NMAE: `0.101213`
- 独立参考对解析参考 NMAE: `0.144727`
- 方差偏差均值: `0.00129731`
- 收敛误差比(末预算/首预算): `0.8663`
- 对数收敛斜率: `-0.1035`
- 收敛判定: `False`

## 焦散亮斑

- `water_reflection_caustic`: 区域 1 个, 默认命中 3815, 高密度参考命中 7661, 平均峰值误差 0.03197147920505769
- `glass_refraction_caustic`: 区域 1 个, 默认命中 7058, 高密度参考命中 14242, 平均峰值误差 0.04878039968366514

## 对照场景方差

- 对照场景A：仅镜面反射: 最差单策略 `light` ROI 方差 0.054597; MIS 方差 6.97832e-05; 对最差单策略下降 99.87%
- 对照场景B：仅漫反射: 最差单策略 `bsdf` ROI 方差 0.0173907; MIS 方差 0.000135572; 对最差单策略下降 99.22%
- 对照场景C：小立体角光源焦散: 最差单策略 `light` ROI 方差 2.36119e-50; MIS 方差 2.34355e-50; 对最差单策略下降 0.00%

## 复核入口

- `python run_render_check.py replay --version v002_bsdf_heavy_depth2`
- `python run_render_check.py compare --a v002_bsdf_heavy_depth2 --b <other_version>`
- 权重明细: `mis_weight_records.csv`
- 不可信像素: `untrustworthy_pixels.csv`
- 区域误差: `region_metrics.csv`
- 收敛明细: `convergence.csv`
