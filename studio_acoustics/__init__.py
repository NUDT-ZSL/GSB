"""Deterministic 5.1 studio acoustics analysis and compensation toolkit."""

from .errors import DesignValidationError
from .simulator import generate_design_package

__all__ = ["DesignValidationError", "generate_design_package"]

__version__ = "1.0.0"
