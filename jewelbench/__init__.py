"""jewelbench: 本地固定种子的珠宝微距多焦面平场/掩码/alpha/合成处理台。

全部计算仅依赖 NumPy，样本与真值由固定种子本地生成，不访问网络或外部素材。
"""

from .config import Config

__all__ = ["Config"]
__version__ = "1.0.0"
