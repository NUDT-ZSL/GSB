"""Symmetric integer block quantization for optimizer moments."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np


SCALE_STORAGE_BYTES = 4


@dataclass(frozen=True)
class QuantizationResult:
    values: np.ndarray
    block_scales: tuple[float, ...]
    block_tails: tuple[int, ...]
    bits: int
    block_size: int
    numel: int
    integer_bytes: int
    scale_bytes: int
    storage_bytes: int

    def summary(self) -> dict[str, Any]:
        return {
            "bits": self.bits,
            "block_size": self.block_size,
            "numel": self.numel,
            "num_blocks": len(self.block_scales),
            "block_tails": list(self.block_tails),
            "integer_bytes": self.integer_bytes,
            "scale_bytes": self.scale_bytes,
            "storage_bytes": self.storage_bytes,
        }


def _validate(bits: int, block_size: int) -> None:
    if isinstance(bits, bool) or not isinstance(bits, (int, np.integer)):
        raise ValueError("bits must be an integer")
    if bits < 2 or bits > 31:
        raise ValueError("bits must be in [2, 31]")
    if isinstance(block_size, bool) or not isinstance(block_size, (int, np.integer)):
        raise ValueError("block_size must be an integer")
    if block_size <= 0:
        raise ValueError("block_size must be positive")


def quantize_dequantize(
    array: np.ndarray,
    *,
    bits: int,
    block_size: int,
    preserve_nonzero: bool = False,
) -> QuantizationResult:
    """Return dequantized values and the serialized integer-block statistics."""

    _validate(bits, block_size)
    source = np.asarray(array, dtype=np.float64)
    flat = source.ravel()
    qmax = (1 << (bits - 1)) - 1
    qmin = -qmax
    reconstructed = np.empty_like(flat)
    scales: list[float] = []
    tails: list[int] = []

    for start in range(0, flat.size, block_size):
        block = flat[start : start + block_size]
        absolute_max = float(np.max(np.abs(block)))
        scale = absolute_max / qmax if absolute_max > 0.0 else 1.0
        integers = np.rint(block / scale)
        integers = np.clip(integers, qmin, qmax)
        if preserve_nonzero:
            integers = np.where(
                (block > 0.0) & (integers == 0.0), 1.0, integers
            )
        reconstructed[start : start + block.size] = integers * scale
        scales.append(scale)
        tails.append(int(block.size))

    num_blocks = len(scales)
    integer_bytes = (flat.size * bits + 7) // 8
    scale_bytes = num_blocks * SCALE_STORAGE_BYTES
    return QuantizationResult(
        values=reconstructed.reshape(source.shape),
        block_scales=tuple(scales),
        block_tails=tuple(tails),
        bits=bits,
        block_size=block_size,
        numel=int(flat.size),
        integer_bytes=integer_bytes,
        scale_bytes=scale_bytes,
        storage_bytes=integer_bytes + scale_bytes,
    )


def state_layout(
    parameter_shapes: tuple[tuple[str, tuple[int, ...]], ...],
    block_size: int,
) -> list[dict[str, Any]]:
    if block_size <= 0:
        raise ValueError("block_size must be positive")
    result: list[dict[str, Any]] = []
    for name, shape in parameter_shapes:
        numel = math.prod(shape) if shape else 1
        blocks = math.ceil(numel / block_size)
        tail = numel - (blocks - 1) * block_size if blocks else 0
        result.append(
            {
                "parameter_name": name,
                "shape": list(shape),
                "numel": numel,
                "num_blocks": blocks,
                "tail_elements": tail,
            }
        )
    return result


def state_bytes(
    parameter_shapes: tuple[tuple[str, tuple[int, ...]], ...],
    *,
    bits: int,
    block_size: int,
) -> dict[str, Any]:
    if bits < 2 or bits > 31:
        raise ValueError("bits must be in [2, 31]")
    layout = state_layout(parameter_shapes, block_size)
    numel = sum(int(item["numel"]) for item in layout)
    blocks = sum(int(item["num_blocks"]) for item in layout)
    integer_bytes = sum(
        (int(item["numel"]) * bits + 7) // 8 for item in layout
    )
    scale_bytes = blocks * SCALE_STORAGE_BYTES
    return {
        "numel": numel,
        "num_blocks": blocks,
        "integer_bytes": integer_bytes,
        "scale_bytes": scale_bytes,
        "storage_bytes": integer_bytes + scale_bytes,
    }


def raw_state_bytes(
    parameter_shapes: tuple[tuple[str, tuple[int, ...]], ...],
    *,
    itemsize: int = 4,
) -> int:
    numel = sum(
        int(math.prod(shape) if shape else 1) for _, shape in parameter_shapes
    )
    return 2 * numel * itemsize


def level_storage(
    parameter_shapes: tuple[tuple[str, tuple[int, ...]], ...],
    *,
    momentum_bits: int,
    variance_bits: int,
    block_size: int,
) -> dict[str, Any]:
    momentum = state_bytes(
        parameter_shapes, bits=momentum_bits, block_size=block_size
    )
    variance = state_bytes(
        parameter_shapes, bits=variance_bits, block_size=block_size
    )
    raw = raw_state_bytes(parameter_shapes)
    total = momentum["storage_bytes"] + variance["storage_bytes"]
    return {
        "raw_state_bytes": raw,
        "momentum_state_bytes": momentum["storage_bytes"],
        "variance_state_bytes": variance["storage_bytes"],
        "total_state_bytes": total,
        "compression_ratio": raw / total if total else 0.0,
        "momentum": momentum,
        "variance": variance,
    }
