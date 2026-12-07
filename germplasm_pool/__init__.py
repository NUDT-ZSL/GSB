"""Thin-pool admission accounting for germplasm long-term copy storage.

The package intentionally depends only on the Python standard library.
"""

from .analysis import analyze_scenario
from .config import load_scenario, scenario_to_dict, write_scenario
from .generator import generate_scenario

__all__ = [
    "analyze_scenario",
    "generate_scenario",
    "load_scenario",
    "scenario_to_dict",
    "write_scenario",
]
