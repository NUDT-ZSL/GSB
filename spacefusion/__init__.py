"""
航天任务演示序列确定性多帧融合内核。

仅依赖 NumPy 与 Python 标准库；所有样本由固定种子内生，
不使用任何外部影像或真实相机数据。

子模块：
  config       全局配置与阈值
  geometry     位姿变换、多边形栅格化、卷积与重采样
  generator    确定性样本生成（整数像素 RGB + 解析真值）
  regions      前景/背景/光晕/边缘分区
  metrics      局部清晰度、亮度直方图、曝光状态
  weights      融合权重（清晰度 × 曝光适宜性）
  weight_audit 独立权重推导与逐像素核对
  fusion       位姿配准、归一化加权融合、贡献摘要
  verification 与解析真值比对的画质核验
  store        持久化、指纹、检查点
  pipeline     全量/增量/中断续算编排
  trend        整体趋势摘要
"""

__version__ = "1.0.0"
