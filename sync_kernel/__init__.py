"""Deterministic timecode synchronisation verification kernel."""

from .engine import verify_project
from .generator import DEFAULT_SEED, generate_sample
from .incremental import (
    apply_patch_sequence,
    compare_event_rows,
    verify_incremental,
)
from .model import KernelInputError, normalize_project
from .telemetry import normalize_telemetry

__all__ = [
    "DEFAULT_SEED",
    "KernelInputError",
    "apply_patch_sequence",
    "compare_event_rows",
    "generate_sample",
    "normalize_project",
    "normalize_telemetry",
    "verify_incremental",
    "verify_project",
]

__version__ = "1.0.0"
