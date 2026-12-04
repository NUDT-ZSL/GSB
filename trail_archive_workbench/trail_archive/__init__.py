"""步道维护档案分层归档处理台。

模块划分：
- synthetic: 固定种子巡检记录单样本与真值生成器
- lab: sRGB->Lab 与色相/饱和度特征
- segment: Lab 概率分布与初始掩膜、梯度细化
- crossing: 笔顺样例方向场与交叉区像素归属
- reconstruct: 被覆盖笔画插值重建
- background: 块匹配 + 泊松纹理背景修补
- report/store/review/dashboard/pipeline: 持久化、误差清单、复核裁决与 CLI
- verify: 真值核对与验收检查
"""

__version__ = "1.0.0"
GENERATOR_SEED = 20261205
