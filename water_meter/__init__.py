"""Deterministic water-meter character and usage anomaly analysis."""

__version__ = "1.0.0"

from .config import AnalysisConfig
from .pipeline import AnalysisRun, analyze_dataset, extract_features

__all__ = ["AnalysisConfig", "AnalysisRun", "analyze_dataset", "extract_features"]
