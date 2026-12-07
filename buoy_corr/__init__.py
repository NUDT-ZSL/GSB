"""Buoy multi-sensor sliding-window correlation operator (offline, NumPy)."""

__version__ = "1.0.0"
__all__ = [
    "Code",
    "Reporter",
    "PipelineConfig",
    "run_pipeline",
    "generate_dataset",
    "run_sensitivity",
]

from .codes import Code, Reporter
from .config import PipelineConfig, ConfigError
from .data_generator import generate_dataset
from .pipeline import run_pipeline
from .sensitivity import run_sensitivity
