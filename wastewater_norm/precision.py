"""Low-precision storage simulation with FP32 accumulation."""

from __future__ import annotations

import numpy as np

from .errors import BusinessError


SUPPORTED_PRECISIONS = ("fp32", "fp16", "bf16")
_ALIASES = {
    "fp32": "fp32",
    "float32": "fp32",
    "single": "fp32",
    "fp16": "fp16",
    "float16": "fp16",
    "half": "fp16",
    "bf16": "bf16",
    "bfloat16": "bf16",
}

_FP16_MAX = np.float32(65504.0)
_BF16_MAX = np.float32(3.3895313892515355e38)


def normalize_precision(precision: str) -> str:
    if not isinstance(precision, str):
        raise BusinessError(
            code="E_INVALID_PRECISION",
            message=f"precision must be a string, got {type(precision).__name__}",
            field="precision",
            detail={"value": repr(precision), "supported": list(SUPPORTED_PRECISIONS)},
        )
    normalized = _ALIASES.get(precision.strip().lower())
    if normalized is None:
        raise BusinessError(
            code="E_INVALID_PRECISION",
            message=f"unsupported precision {precision!r}",
            field="precision",
            detail={"value": precision, "supported": list(SUPPORTED_PRECISIONS)},
        )
    return normalized


def round_bfloat16(values: np.ndarray) -> np.ndarray:
    """Round float32 values to BF16 storage, returning float32 numbers."""

    array = np.ascontiguousarray(values, dtype=np.float32)
    bit_pattern = array.view(np.uint32)
    lsb = (bit_pattern >> np.uint32(16)) & np.uint32(1)
    rounding_bias = np.uint32(0x7FFF) + lsb
    rounded = (bit_pattern + rounding_bias) & np.uint32(0xFFFF0000)
    return rounded.view(np.float32).astype(np.float32, copy=False)


def cast_to_precision(values: np.ndarray, precision: str) -> np.ndarray:
    """Simulate storage in the target precision.

    Accumulation remains FP32. Values outside the finite target range are
    saturated, not converted to Inf, so a sensor spike cannot poison the
    downstream statistics or exponent path.
    """

    normalized = normalize_precision(precision)
    array = np.asarray(values)

    if normalized == "fp32":
        finite_max = np.finfo(np.float32).max
        clipped = np.clip(array, -finite_max, finite_max)
        return np.asarray(clipped, dtype=np.float32)

    if normalized == "fp16":
        clipped = np.clip(array, -_FP16_MAX, _FP16_MAX)
        with np.errstate(over="ignore", invalid="ignore"):
            return np.asarray(clipped, dtype=np.float16).astype(np.float32)

    clipped = np.clip(array, -_BF16_MAX, _BF16_MAX)
    with np.errstate(over="ignore", invalid="ignore"):
        rounded = round_bfloat16(np.asarray(clipped, dtype=np.float32))
    # Rounding near the upper boundary can still produce Inf; clamp one final
    # time while retaining the BF16 value grid.
    return np.minimum(np.maximum(rounded, -_BF16_MAX), _BF16_MAX).astype(
        np.float32, copy=False
    )


def finalize_output(values: np.ndarray, precision: str) -> np.ndarray:
    """Round the final fused tensor to the configured output precision."""

    return cast_to_precision(values, precision)
