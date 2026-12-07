"""Deterministic page-wise speculative correction service."""

from .decoding import (
    compare_position,
    first_rejection,
    total_variation,
    verify_batch,
    verify_manual_acceptance,
)
from .generator import generate_sample
from .residency import ResidencyError, build_residency_plan, validate_pair
from .service import CorrectionService, InjectedFailure
from .store import StateStore

__all__ = [
    "CorrectionService",
    "InjectedFailure",
    "ResidencyError",
    "StateStore",
    "build_residency_plan",
    "compare_position",
    "first_rejection",
    "generate_sample",
    "total_variation",
    "validate_pair",
    "verify_batch",
    "verify_manual_acceptance",
]

