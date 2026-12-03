"""Offline teaching-resource matching and exploration kernel."""

from .config import ExplorationConfig
from .engine import ExplorationKernel
from .errors import KernelError

__all__ = ["ExplorationConfig", "ExplorationKernel", "KernelError"]
