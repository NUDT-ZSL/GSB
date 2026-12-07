"""Offline change-point analysis toolkit for multi-station flow series.

The package works fully offline. Its only third-party dependency is NumPy;
all storage uses the standard-library :mod:`sqlite3` module.
"""

from .config import DetectConfig, SENSITIVITY_PRESETS
from .generator import SampleGenerator
from .pipeline import run_pipeline

__all__ = [
    "DetectConfig",
    "SENSITIVITY_PRESETS",
    "SampleGenerator",
    "run_pipeline",
]

__version__ = "1.0.0"
