"""夜间红外拖影分析管线：轨迹关联、PSF 合成、非盲去卷积与清晰度核验。"""

from .generator import generate_sample
from .pipeline import acceptance_report, run_full_pipeline

__all__ = ["generate_sample", "run_full_pipeline", "acceptance_report"]

