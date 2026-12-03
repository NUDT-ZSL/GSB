"""Independent reference optical flow: dense full-search block matching (SAD).

This implementation deliberately uses a different algorithm family from
``app.flow.lucas_kanade_flow`` (template matching with an exhaustive integer
displacement search vs. gradient-based pyramid LK). The scoring harness runs
both estimators and compares the resulting per-frame scores frame by frame.
"""

from __future__ import annotations

import numpy as np

from .flow import box_sum
from .imaging import to_gray


def _shifted_image(image: np.ndarray, dy: int, dx: int) -> np.ndarray:
    height, width = image.shape
    y_index = np.clip(np.arange(height)[:, None] + dy, 0, height - 1)
    x_index = np.clip(np.arange(width)[None, :] + dx, 0, width - 1)
    return image[y_index, x_index]


def block_match_flow(
    frame0: np.ndarray,
    frame1: np.ndarray,
    search_radius: int = 10,
    block_radius: int = 8,
) -> np.ndarray:
    """Dense per-pixel block-matching flow with SAD over a square window."""
    gray0 = to_gray(frame0).astype(np.float32)
    gray1 = to_gray(frame1).astype(np.float32)
    height, width = gray0.shape

    costs: list[np.ndarray] = []
    shifts: list[tuple[int, int]] = []
    for dy in range(-search_radius, search_radius + 1):
        for dx in range(-search_radius, search_radius + 1):
            shifted1 = _shifted_image(gray1, dy, dx)
            difference = np.abs(gray0 - shifted1)
            cost = box_sum(difference.astype(np.float64), block_radius).astype(np.float32)
            costs.append(cost)
            shifts.append((dy, dx))

    cost_stack = np.stack(costs, axis=0)
    best_index = np.argmin(cost_stack, axis=0)
    flow = np.zeros((height, width, 2), dtype=np.float64)
    for shift_index, (dy, dx) in enumerate(shifts):
        mask = best_index == shift_index
        flow[mask, 0] = float(dx)
        flow[mask, 1] = float(dy)
    return flow
