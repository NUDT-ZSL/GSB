"""Offline proofing-stage analyzer for fixed-camera dough image sequences."""

from .config import AnalyzerConfig, GeneratorConfig, LoaderConfig, SegmentationConfig, StageConfig
from .generator import generate_dataset
from .loader import load_frame_sequence
from .pipeline import analyze_dataset
from .storage import AnalysisStore, query_frame
from .validation import verify_analysis

__all__ = [
    "AnalyzerConfig",
    "GeneratorConfig",
    "LoaderConfig",
    "SegmentationConfig",
    "StageConfig",
    "AnalysisStore",
    "analyze_dataset",
    "generate_dataset",
    "load_frame_sequence",
    "query_frame",
    "verify_analysis",
]
