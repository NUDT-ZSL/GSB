"""Integer Walsh-Hadamard transform used by the layer codec."""

from __future__ import annotations

import numpy as np

H8 = np.asarray(
    [
        [1, 1, 1, 1, 1, 1, 1, 1],
        [1, -1, 1, -1, 1, -1, 1, -1],
        [1, 1, -1, -1, 1, 1, -1, -1],
        [1, -1, -1, 1, 1, -1, -1, 1],
        [1, 1, 1, 1, -1, -1, -1, -1],
        [1, -1, 1, -1, -1, 1, -1, 1],
        [1, 1, -1, -1, -1, -1, 1, 1],
        [1, -1, -1, 1, -1, 1, 1, -1],
    ],
    dtype=np.int32,
)


def forward_wht(block: np.ndarray) -> np.ndarray:
    """Return the unnormalised 2-D integer Hadamard transform."""

    values = np.asarray(block, dtype=np.int32)
    if values.shape != (8, 8):
        raise ValueError(f"expected an 8x8 block, got {values.shape}")
    return H8 @ values @ H8.T


def inverse_wht(coefficients: np.ndarray) -> np.ndarray:
    """Invert :func:`forward_wht` exactly for integer input blocks."""

    values = np.asarray(coefficients, dtype=np.int64)
    if values.shape != (8, 8):
        raise ValueError(f"expected an 8x8 coefficient block, got {values.shape}")
    recovered = H8.T.astype(np.int64) @ values @ H8.astype(np.int64)
    return np.rint(recovered / 64.0).astype(np.int32)


def quantize(coefficients: np.ndarray, qstep: int) -> np.ndarray:
    """Symmetric integer quantizer with deterministic half-away-from-zero rounding."""

    if qstep < 1:
        raise ValueError("qstep must be positive")
    values = np.asarray(coefficients, dtype=np.int32)
    magnitude = (np.abs(values) + qstep // 2) // qstep
    return np.where(values < 0, -magnitude, magnitude).astype(np.int16)


def dequantize(quantized: np.ndarray, qstep: int) -> np.ndarray:
    return np.asarray(quantized, dtype=np.int32) * int(qstep)


def block_coordinates(mask: np.ndarray, block_size: int = 8) -> list[tuple[int, int]]:
    height, width = mask.shape
    coordinates: list[tuple[int, int]] = []
    for y in range(0, height, block_size):
        for x in range(0, width, block_size):
            if mask[y : y + block_size, x : x + block_size].any():
                coordinates.append((y, x))
    return coordinates
