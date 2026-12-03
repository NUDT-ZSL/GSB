"""Fused LayerNorm + online Softmax preprocessing for wastewater assay data."""

from .errors import BusinessError
from .fused import (
    FusedResult,
    blocked_mean_variance,
    fused_layer_norm_softmax,
    memory_comparison,
    separate_two_pass,
)
from .metrics import build_error_ledger
from .precision import SUPPORTED_PRECISIONS, normalize_precision
from .reference import ReferenceResult, reference_layer_norm_softmax
from .synthetic import SyntheticCase, generate_case, generate_cases, load_config

__all__ = [
    "BusinessError",
    "FusedResult",
    "ReferenceResult",
    "SyntheticCase",
    "SUPPORTED_PRECISIONS",
    "blocked_mean_variance",
    "build_error_ledger",
    "fused_layer_norm_softmax",
    "generate_case",
    "generate_cases",
    "load_config",
    "memory_comparison",
    "normalize_precision",
    "reference_layer_norm_softmax",
    "separate_two_pass",
]
