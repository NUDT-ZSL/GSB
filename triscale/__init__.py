"""Deterministic mixed-precision triangular-solve platform analysis."""

from .generator import GeneratorConfig, generate_dataset
from .pipeline import run_pipeline

__all__ = ["GeneratorConfig", "generate_dataset", "run_pipeline"]
__version__ = "1.0.0"
