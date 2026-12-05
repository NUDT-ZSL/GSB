from __future__ import annotations

from typing import Any

import numpy as np

from .array_ops import boundary_mask
from .sample import Sample


def build_diagnostic_image(
    fused: np.ndarray,
    seam_metrics: list[dict[str, Any]],
    predicted_mask: np.ndarray,
    truth_mask: np.ndarray,
    sample: Sample,
) -> np.ndarray:
    base = np.clip(np.asarray(fused, dtype=np.float64), 0, 255).astype(np.uint8)
    diagnostic = np.stack([base, base, base], axis=2).astype(np.float64)

    brightness_heat = np.zeros((sample.height, sample.width), dtype=np.float64)
    variance_heat = np.zeros((sample.height, sample.width), dtype=np.float64)
    for metric in seam_metrics:
        x = int(metric["position_x"])
        radius = 8
        x0 = max(0, x - radius)
        x1 = min(sample.width, x + radius)
        distance = np.abs(np.arange(x0, x1) - x) / max(1.0, float(radius))
        profile = np.exp(-2.5 * distance * distance)
        brightness_value = min(
            float(metric["brightness_diff"])
            / max(float(metric["brightness_tolerance"]), 1.0e-6),
            2.0,
        ) / 2.0
        variance_value = min(
            float(metric["variance_diff"])
            / max(float(metric["variance_tolerance"]), 1.0e-6),
            2.0,
        ) / 2.0
        brightness_heat[:, x0:x1] = np.maximum(
            brightness_heat[:, x0:x1],
            brightness_value * profile[None, :],
        )
        variance_heat[:, x0:x1] = np.maximum(
            variance_heat[:, x0:x1],
            variance_value * profile[None, :],
        )

    diagnostic[:, :, 0] += 125.0 * brightness_heat
    diagnostic[:, :, 2] += 115.0 * variance_heat
    diagnostic[:, :, 1] -= 55.0 * variance_heat
    diagnostic[:, :, 1] -= 35.0 * brightness_heat

    prediction = np.asarray(predicted_mask, dtype=bool)
    diagnostic[:, :, 0] -= 45.0 * prediction
    diagnostic[:, :, 1] += 110.0 * prediction
    diagnostic[:, :, 2] -= 20.0 * prediction

    truth_edge = boundary_mask(truth_mask)
    diagnostic[:, :, 0] += 130.0 * truth_edge
    diagnostic[:, :, 1] += 90.0 * truth_edge
    diagnostic[:, :, 2] -= 35.0 * truth_edge

    for seam in sample.seams:
        x = int(seam["x"])
        diagnostic[:, x, :] = np.asarray([220.0, 20.0, 220.0])

    return np.clip(np.rint(diagnostic), 0, 255).astype(np.uint8)
