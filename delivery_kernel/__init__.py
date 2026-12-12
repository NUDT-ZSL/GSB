"""Deterministic subscription-group delivery adjudication kernel."""

from .kernel import KernelRun, run_kernel
from .model import DeliveryConfig, GroupConfig

__version__ = "1.0.0"

__all__ = [
    "DeliveryConfig",
    "GroupConfig",
    "KernelRun",
    "run_kernel",
    "__version__",
]
