"""Driver-training video analysis pipeline.

The package intentionally depends only on NumPy and the Python standard library.
"""

from .config import AnalysisConfig
from .pipeline import AnalysisResult, run_analysis

__all__ = ["AnalysisConfig", "AnalysisResult", "run_analysis"]
__version__ = "1.0.0"
