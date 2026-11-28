"""Deterministic long-transaction coordination kernel for campus lab bookings."""

from .engine import Engine, SimulatedCrash
from .model import WorkflowValidationError, load_workflow, normalize_workflow

__all__ = [
    "Engine",
    "SimulatedCrash",
    "WorkflowValidationError",
    "load_workflow",
    "normalize_workflow",
]

__version__ = "1.0.0"
