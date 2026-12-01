"""确定性皮影姿态本地工作台。

模块划分：
- geometry  距离场、胶囊体、法向等 NumPy 几何工具
- skeleton  关节树定义与前向运动学
- samples   固定种子样本构造与落盘
- parser    姿态文本解析（E_POSE）
- encoder   条件张量编码（E_COND）
- generator 固定种子由粗到细逐步生成
- verify    轮廓一致性与关节偏差核验（E_OUTLINE）
- scoring   一致性评分与采用建议
- archive   SQLite 结果归档
- pipeline  串联命令式入口
"""

__all__ = [
    "errors",
    "geometry",
    "skeleton",
    "samples",
    "parser",
    "encoder",
    "generator",
    "verify",
    "scoring",
    "archive",
    "pipeline",
]
