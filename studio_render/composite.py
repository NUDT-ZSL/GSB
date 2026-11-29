"""Ordered alpha compositing of coverage buffers over a background frame."""

from __future__ import annotations

import numpy as np


def composite_layer(frame: np.ndarray, coverage: np.ndarray,
                    fill: tuple[int, ...],
                    safe_area: tuple[int, int, int, int]) -> np.ndarray:
    """Alpha-composite one RGBA path layer, clipped to the safe area.

    The frame is updated in place.  Safe-area clipping zeroes the layer
    outside the rectangle; text contrast evaluation samples the unclipped
    background independently, so subtitle tails still get judged.
    """
    sx0, sy0, sx1, sy1 = safe_area
    alpha = coverage.astype(np.float64) * (float(fill[3]) / 255.0)
    clipped = np.zeros_like(alpha)
    clipped[sy0:sy1, sx0:sx1] = alpha[sy0:sy1, sx0:sx1]
    color = np.asarray(fill[:3], dtype=np.float64)
    a = clipped[..., None]
    frame[:] = frame * (1.0 - a) + color[None, None, :] * a
    return frame


def quantize_frame(frame: np.ndarray) -> np.ndarray:
    """Deterministic rounding to 8-bit channels (round-half-up)."""
    return np.floor(np.clip(frame, 0.0, 255.0) + 0.5).astype(np.uint8)
