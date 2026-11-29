"""Deterministic dive-training route and visibility planner."""

from .errors import ERROR_CODES, BusinessError
from .generate import generate_project, generate_revisions
from .simulate import simulate_project

__all__ = [
    "ERROR_CODES",
    "BusinessError",
    "generate_project",
    "generate_revisions",
    "simulate_project",
]

__version__ = "1.0.0"
