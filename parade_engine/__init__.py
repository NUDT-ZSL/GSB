"""Deterministic parade experience engineering engine."""

from .generator import generate_project
from .engine import (
    ParadeEngine,
    build_report,
    compile_project,
    compare_frame_results,
)
from .revision import evaluate_revision, evaluate_demo_revisions
from .validation import validate_project

__all__ = [
    "ParadeEngine",
    "build_report",
    "compile_project",
    "compare_frame_results",
    "evaluate_demo_revisions",
    "evaluate_revision",
    "generate_project",
    "validate_project",
]

__version__ = "1.0.0"
