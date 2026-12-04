"""深海观测站双波段影像金字塔融合工具包。

模块划分：
- config:    融合参数与参数版本标识
- generator: 固定种子双波段场景生成器（独立基准）
- pyramid:   一致边界填充的拉普拉斯金字塔与无误差重构
- filters:   卷积 / 盒式窗口统计 / Sobel / 双线性采样
- weights:   局部声学强度 + 可见光梯度联合权重
- anisotropic: 结构张量主方向各向异性平滑
- fuse:      逐级权重融合与底图重构
- edges:     边缘偏移对照与偏差清单
- anomalies: 声学异常区域保留率
- visualize: 权重图 / 偏差位置叠加图层导出
- snapshots: 带版本标识的快照存储与旧快照版本闸门
- pipeline:  单次融合全流程编排
"""

__version__ = "1.0.0"
SCHEMA_VERSION = "1.0.0"
GENERATOR_VERSION = "gen-seed20261205-v3"
