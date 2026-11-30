"""FP16 and BF16 quantization simulation using NumPy."""

from __future__ import annotations

import numpy as np


_PRECISION_ALIASES = {
    "fp32": "fp32",
    "float32": "fp32",
    "none": "fp32",
    "fp16": "fp16",
    "float16": "fp16",
    "bf16": "bf16",
    "bfloat16": "bf16",
}


def normalize_precision(precision: str) -> str:
    key = precision.strip().lower()
    if key not in _PRECISION_ALIASES:
        raise ValueError(f"unsupported precision: {precision}")
    return _PRECISION_ALIASES[key]


def quantize_logits(values: object, precision: str) -> np.ndarray:
    """Quantize with round-to-nearest-even and return exact float64 carriers."""

    normalized = normalize_precision(precision)
    array = np.asarray(values, dtype=np.float64)
    if normalized == "fp32":
        return array.astype(np.float64, copy=True)
    if normalized == "fp16":
        with np.errstate(over="ignore", invalid="ignore"):
            return array.astype(np.float16).astype(np.float64)

    with np.errstate(over="ignore", invalid="ignore"):
        float32_values = array.astype(np.float32)
    bits = float32_values.view(np.uint32).copy()
    least_significant_bit = (bits >> np.uint32(16)) & np.uint32(1)
    rounded = bits + np.uint32(0x7FFF) + least_significant_bit
    rounded &= np.uint32(0xFFFF0000)
    return rounded.view(np.float32).astype(np.float64)
