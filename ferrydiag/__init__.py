"""渡轮靠泊组件启用顺序诊断系统（仅使用 Python 标准库）。"""

from .generate import DEFAULT_SEED, generate_sample
from .pipeline import run_pipeline

__all__ = ["DEFAULT_SEED", "generate_sample", "run_pipeline"]
__version__ = "1.0.0"
