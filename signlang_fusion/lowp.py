"""FP16 and BF16 storage simulation.

NumPy 2.x has no native bfloat16 dtype.  BF16 values are therefore stored as
float32 arrays whose payload bits are rounded to the nearest BF16 value.  The
logical byte count remains two bytes per element.
"""

from __future__ import annotations

import numpy as np


FP16_MAX = float(np.finfo(np.float16).max)
BF16_MAX = 3.3895313892515355e38


def storage_max(precision: str) -> float:
    return FP16_MAX if precision == "fp16" else BF16_MAX


def quantize_bf16(values: np.ndarray) -> np.ndarray:
    """Round float32 values to BF16 using round-to-nearest-even."""

    arr = np.asarray(values, dtype=np.float32)
    bits = np.ascontiguousarray(arr).view(np.uint32).copy()
    lsb = (bits >> np.uint32(16)) & np.uint32(1)
    rounded = bits + np.uint32(0x7FFF) + lsb
    rounded &= np.uint32(0xFFFF0000)
    return rounded.view(np.float32)


def quantize_for_storage(values: np.ndarray, precision: str) -> tuple[np.ndarray, int]:
    """Return (stored array, saturation count).

    FP16 results use native float16.  BF16 results use float32 containers with
    BF16 payloads so downstream NumPy arithmetic can consume them directly.
    """

    arr = np.asarray(values, dtype=np.float32)
    finite_limit = storage_max(precision)
    saturation_count = int(np.count_nonzero(np.abs(arr) > finite_limit))
    clipped = np.clip(arr, -finite_limit, finite_limit, dtype=np.float32)
    if precision == "fp16":
        return np.asarray(clipped, dtype=np.float16), saturation_count
    return quantize_bf16(clipped), saturation_count


def as_float32(values: np.ndarray) -> np.ndarray:
    return np.asarray(values, dtype=np.float32)


def storage_dtype_name(precision: str) -> str:
    return "float16" if precision == "fp16" else "bfloat16(simulated-float32-container)"
