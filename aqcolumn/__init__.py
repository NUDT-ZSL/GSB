"""Offline columnar execution kernel for air-quality monitoring batches."""

from .engine import Table, run_cascade, plan_cascade, scalar_evaluate
from .expression import parse_expression
from .generator import generate_dataset
from .pipeline import build_report, execute_pipeline

__all__ = [
    "Table",
    "run_cascade",
    "plan_cascade",
    "scalar_evaluate",
    "parse_expression",
    "generate_dataset",
    "build_report",
    "execute_pipeline",
]
