"""Orienteering course visibility and evidence diagnostics."""

from .analysis import analyze, terrain_report
from .generator import build_default_dataset
from .model import Dataset, load_dataset, save_dataset

__version__ = "1.0.0"

__all__ = [
    "Dataset",
    "analyze",
    "build_default_dataset",
    "load_dataset",
    "save_dataset",
    "terrain_report",
    "__version__",
]
