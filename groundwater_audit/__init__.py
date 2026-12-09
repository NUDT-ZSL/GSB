"""Local, reproducible stratified groundwater exceedance estimator."""

from .kernel import estimate_from_path, estimate_ledger
from .io import load_ledger
from .validation import validate_estimate

__all__ = [
    "estimate_from_path",
    "estimate_ledger",
    "load_ledger",
    "validate_estimate",
]

__version__ = "1.0.0"
