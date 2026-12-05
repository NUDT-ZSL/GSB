"""Deterministic patrol sightline and progressive-hint inference kernel."""

from .engine import analyze, analyze_level
from .alert import apply_alert_step, audit_alert_reference
from .errors import BusinessError
from .generator import build_level_config, generate_fixture
from .incremental import incremental_analyze
from .loader import load_level
from .sightline import SightlineModel, compute_visibility, trace_closed_supercover

__all__ = [
    "BusinessError",
    "SightlineModel",
    "analyze",
    "analyze_level",
    "apply_alert_step",
    "audit_alert_reference",
    "build_level_config",
    "compute_visibility",
    "generate_fixture",
    "incremental_analyze",
    "load_level",
    "trace_closed_supercover",
]

__version__ = "1.0.0"
