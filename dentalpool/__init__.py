"""Dental mesh sliding-window pooling workbench (NumPy-only core)."""

from .config import PoolConfig, load_config, validate_config
from .engine import RunResult, run_pipeline, run_from_manifest
from .errors import (
    E_GRAD,
    E_MESH,
    WorkbenchError,
    GradientConservationError,
    MeshValidationError,
)

__version__ = "1.0.0"

__all__ = [
    "PoolConfig",
    "load_config",
    "validate_config",
    "RunResult",
    "run_pipeline",
    "run_from_manifest",
    "E_GRAD",
    "E_MESH",
    "WorkbenchError",
    "GradientConservationError",
    "MeshValidationError",
    "__version__",
]
