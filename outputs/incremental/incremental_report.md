# 局部增量重算 vs 全量重算对照

## add_harmonic_frequency（调整掩码频点：新增二阶谐波陷波中心）
- 参数：{'bandwidth_bins': 2.0, 'harmonic_orders': [1]} → {'bandwidth_bins': 2.0, 'harmonic_orders': [1, 2]}
- 只重算受影响频率分量：26 个 bin
- 变化图像：|Δ|>0.05gray 的像素 261325 个，变化包络 bbox(y0,x0,y1,x1)=[0, 0, 511, 511]
- Δ 统计：max=9.1032 gray, rms=6.36536
- 逐像素对照（float64）：max|Δ|=8.527e-14，超阈像素 0，一致=True
- 逐像素对照（uint8 产物）：最大差 0，不同像素 0，完全一致=True

## widen_bandwidth（调整带宽：陷波半径 2.0 → 3.5 bins）
- 参数：{'bandwidth_bins': 2.0, 'harmonic_orders': [1, 2]} → {'bandwidth_bins': 3.5, 'harmonic_orders': [1, 2]}
- 只重算受影响频率分量：96 个 bin
- 变化图像：|Δ|>0.05gray 的像素 201148 个，变化包络 bbox(y0,x0,y1,x1)=[0, 0, 511, 511]
- Δ 统计：max=1.6001 gray, rms=0.20135
- 逐像素对照（float64）：max|Δ|=1.137e-13，超阈像素 0，一致=True
- 逐像素对照（uint8 产物）：最大差 0，不同像素 0，完全一致=True

