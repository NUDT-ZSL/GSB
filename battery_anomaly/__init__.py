"""电池循环老化异常分流离线流水线。

模块划分：
- config:       固定种子、路径与口径常量
- synthetic:    固定整数种子的试验批次/循环段/代价表生成
- features:     等间隔重采样与四项特征提取（含缺失窗口回退）
- preprocess:   稳健标准化、近零方差回退与低相关冗余剔除
- modeling:     异常概率模型、留出集 AUC 与概率分层直方图
- calibration:  等渗回归独立校准与分箱偏差表
- decision:     期望代价、阈值网格搜索、三种口径分流与稳定排序
- persistence:  SQLite 持久化
- reporting:    图表与 Markdown 汇总
- pipeline:     主流程编排
"""

__all__ = [
    "config",
    "synthetic",
    "features",
    "preprocess",
    "modeling",
    "calibration",
    "decision",
    "persistence",
    "reporting",
    "pipeline",
]
