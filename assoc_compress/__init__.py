"""确定性候选关联构建与压缩算子组件。

模块划分：
- ``generator``: 固定种子合成测区（地物/轨迹/观测/候选关联）生成器与内容指纹。
- ``builder``: 从地物、观测、轨迹构建按地物行组织的候选关联，执行引用校验（E_REF）。
- ``operator``: 基于 PyTorch 的段内排序、行内 TopK、偏移前缀账本与 Scatter 压缩写入及布局校验。
- ``reference``: 独立于 Scatter 路径的逐行参考核算器（仅标准库 + NumPy）。
- ``metrics``: 行长度分布、截断统计与散落/压缩布局访存连续性指标。
- ``report`` / ``pipeline``: 产物落盘、报告与端到端编排。
"""

__version__ = "1.0.0"

REPORT_SCHEMA = "assoc-compress-report-v1"

