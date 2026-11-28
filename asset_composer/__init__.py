"""Offline, deterministic composition kernel for post-production assets."""

from .engine import Engine, KernelResult
from .parser import load_project_data, load_project_file, parse_project

__all__ = [
    "Engine",
    "KernelResult",
    "load_project_data",
    "load_project_file",
    "parse_project",
]

__version__ = "1.0.0"
