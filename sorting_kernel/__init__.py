"""Deterministic conveyor sorting congestion kernel.

The package is intentionally standard-library only.  The public entry points
are :func:`sorting_kernel.generator.generate_sample`,
:func:`sorting_kernel.simulator.simulate`, and
:func:`sorting_kernel.recompute.recompute_adjustment`.
"""

from .model import (
    Device,
    Edge,
    MaintenanceEvent,
    Node,
    Package,
    Scenario,
    fraction,
    json_dumps,
    format_time,
)
from .validation import load_scenario, validate_scenario
from .simulator import simulate
from .generator import generate_sample
from .recompute import apply_adjustment, derive_affected_scope, recompute_adjustment

__all__ = [
    "Device",
    "Edge",
    "MaintenanceEvent",
    "Node",
    "Package",
    "Scenario",
    "fraction",
    "json_dumps",
    "format_time",
    "load_scenario",
    "validate_scenario",
    "simulate",
    "generate_sample",
    "apply_adjustment",
    "derive_affected_scope",
    "recompute_adjustment",
]

__version__ = "1.0.0"
