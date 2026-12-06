"""Deterministic offline simulator for rail switchyard header compression."""

from .engine import SimulationBundle, run_scenario
from .generator import generate_scenario
from .loader import ScenarioValidationError, load_scenario

__all__ = [
    "ScenarioValidationError",
    "SimulationBundle",
    "generate_scenario",
    "load_scenario",
    "run_scenario",
]

__version__ = "1.0.0"
