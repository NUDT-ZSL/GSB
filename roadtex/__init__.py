"""Multi-view road surface restoration for driving-simulator texture updates."""

from importlib import import_module

from .constants import DEFAULT_PARAMETERS, DEFAULT_THRESHOLDS
from .errors import RoadTexError

__all__ = [
    "DEFAULT_PARAMETERS",
    "DEFAULT_THRESHOLDS",
    "RoadTexError",
    "generate_dataset",
    "incremental_recompute",
    "run_full_pipeline",
    "verify_incremental",
]


def __getattr__(name: str):
    if name == "generate_dataset":
        return import_module(".generator", __name__).generate_dataset
    if name in {"run_full_pipeline", "incremental_recompute", "verify_incremental"}:
        return getattr(import_module(".pipeline", __name__), name)
    raise AttributeError(name)
