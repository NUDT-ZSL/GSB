"""果园物候序列训练与检查点恢复计权审计。

该包只依赖 NumPy 与 Python 标准库，全部随机源均由固定种子派生，
连续训练参考与检查点恢复路径共用同一套确定性引擎，保证可跨会话复跑回看。
"""

from .config import CONFIG, DatasetConfig

__all__ = ["CONFIG", "DatasetConfig"]
