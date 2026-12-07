"""Offline cavitation instance inspection for hydro-turbine flow surfaces."""

from .pipeline import generate_sample_dataset, inspect_dataset, load_inspection_result

__all__ = [
    "generate_sample_dataset",
    "inspect_dataset",
    "load_inspection_result",
]

__version__ = "1.0.0"
