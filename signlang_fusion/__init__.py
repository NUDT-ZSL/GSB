"""Fused normalization/activation kernels for sign-language inference."""

__version__ = "1.2.1"

from .config import FusionConfig
from .errors import BusinessError
from .fused import FusedResult, UnfusedResult, fused_norm_activation, unfused_norm_activation
from .reference import reference_norm_activation
from .scheduler import ChunkSchedule

__all__ = [
    "BusinessError",
    "ChunkSchedule",
    "FusionConfig",
    "FusedResult",
    "UnfusedResult",
    "fused_norm_activation",
    "reference_norm_activation",
    "unfused_norm_activation",
]
