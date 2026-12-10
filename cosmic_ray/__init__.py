"""Deterministic cosmic-ray intensity training and accounting."""

from .data import (
    CanonicalSegment,
    PreparedData,
    WindowPlan,
    prepare_dataset,
)
from .engine import TrainConfig, run_distributed, run_reference

__all__ = [
    "CanonicalSegment",
    "PreparedData",
    "WindowPlan",
    "TrainConfig",
    "prepare_dataset",
    "run_reference",
    "run_distributed",
]

__version__ = "1.0.0"
