"""Protein-sequence chunked activation and attention-layout workbench."""

from .config import WorkbenchConfig
from .generator import generate_embedding, generate_partition
from .reporting import WorkbenchResult, build_workbench, write_report

__all__ = [
    "WorkbenchConfig",
    "WorkbenchResult",
    "build_workbench",
    "generate_embedding",
    "generate_partition",
    "write_report",
]
