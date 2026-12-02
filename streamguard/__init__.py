"""Deterministic jitter-buffer and catch-up decision kernel."""

from .config import MeetingConfig
from .kernel import run_kernel
from .scenario import generate_scenario

__all__ = ["MeetingConfig", "generate_scenario", "run_kernel"]
__version__ = "1.0.0"
