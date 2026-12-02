from __future__ import annotations

import math

import numpy as np

from .types import AnalysisParameters, FrameRecord
from .utils import (
    boundary_from_mask,
    convolve_same,
    dilate_mask,
    gaussian_kernel,
    normalize_angle,
)


SOURCE_ESTIMATED = 1
SOURCE_ONE_SIDED = 2
SOURCE_LOW_CONFIDENCE = 3
SOURCE_NO_SUPPORT = 4


def sobel_gradients(image: np.ndarray, valid_mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    padded = np.pad(image, 1, mode="edge")
    gx = (
        padded[:-2, 2:]
        + 2.0 * padded[1:-1, 2:]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2.0 * padded[1:-1, :-2]
        - padded[2:, :-2]
    ) / 4.0
    gy = (
        padded[2:, :-2]
        + 2.0 * padded[2:, 1:-1]
        + padded[2:, 2:]
        - padded[:-2, :-2]
        - 2.0 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
    ) / 4.0
    gx[~valid_mask] = 0.0
    gy[~valid_mask] = 0.0
    return gx, gy


def estimate_direction_field(
    frame: FrameRecord, parameters: AnalysisParameters
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    image = frame.image.astype(np.float64) / 255.0
    valid = frame.valid_mask.astype(bool)
    missing = ~valid
    boundary = boundary_from_mask(missing)
    frame.boundary_mask = boundary
    support_mask = valid & ~dilate_mask(missing, 2)

    gx, gy = sobel_gradients(image, valid)
    weight = support_mask.astype(np.float64)
    radius = max(2, int(parameters.tensor_radius))
    sigma = max(1.5, radius / 2.25)
    kernel = gaussian_kernel(sigma, radius)

    jxx = convolve_same(gx * gx * weight, kernel)
    jyy = convolve_same(gy * gy * weight, kernel)
    jxy = convolve_same(gx * gy * weight, kernel)
    sample_count = convolve_same(weight, kernel)
    area = float(np.sum(kernel))

    yy, xx = np.indices(image.shape, dtype=np.float64)
    mean_x = convolve_same(weight * xx, kernel)
    mean_y = convolve_same(weight * yy, kernel)
    with np.errstate(divide="ignore", invalid="ignore"):
        centroid_x = np.where(sample_count > 1e-9, mean_x / sample_count, xx)
        centroid_y = np.where(sample_count > 1e-9, mean_y / sample_count, yy)
    offset_x = centroid_x - xx
    offset_y = centroid_y - yy
    offset_norm = np.hypot(offset_x, offset_y)

    trace = jxx + jyy
    discriminant = np.sqrt((jxx - jyy) ** 2 + 4.0 * jxy**2)
    coherence = discriminant / np.maximum(trace, 1e-8)
    energy_factor = np.clip(trace / (trace + 2.0e-4), 0.0, 1.0)
    support_factor = np.clip(sample_count / max(1.0, 0.34 * area), 0.0, 1.0)
    one_side_penalty = np.clip(1.0 - offset_norm / max(1.0, 0.72 * radius), 0.34, 1.0)
    confidence = np.clip(
        coherence * energy_factor * support_factor * one_side_penalty,
        0.0,
        1.0,
    )

    normal_angle = 0.5 * np.arctan2(2.0 * jxy, jxx - jyy)
    raw_direction = np.mod(normal_angle + np.pi / 2.0, np.pi)

    one_sided = (
        (offset_norm > 0.24 * radius)
        & (sample_count > 0.08 * area)
        & (sample_count < 0.82 * area)
    )
    reliable = confidence >= parameters.confidence_threshold
    no_support = sample_count <= 0.035 * area

    fallback_weight = np.where(reliable & ~one_sided, confidence, 0.0)
    fallback_kernel = gaussian_kernel(max(4.0, radius * 1.1), max(radius * 2, 12))
    vector_x = convolve_same(fallback_weight * np.cos(2.0 * raw_direction), fallback_kernel)
    vector_y = convolve_same(fallback_weight * np.sin(2.0 * raw_direction), fallback_kernel)
    fallback_norm = np.hypot(vector_x, vector_y)
    with np.errstate(divide="ignore", invalid="ignore"):
        fallback_direction = np.where(
            fallback_norm > 1e-8,
            0.5 * np.arctan2(vector_y, vector_x),
            0.0,
        )
    fallback_direction = np.mod(fallback_direction, np.pi)

    source = np.full(image.shape, SOURCE_ESTIMATED, dtype=np.uint8)
    low_confidence = ~reliable
    source[low_confidence] = SOURCE_LOW_CONFIDENCE
    source[no_support] = SOURCE_NO_SUPPORT
    source[one_sided] = np.where(
        reliable[one_sided],
        SOURCE_ONE_SIDED,
        source[one_sided],
    )

    direction = raw_direction.astype(np.float32)
    direction[low_confidence | one_sided] = fallback_direction[low_confidence | one_sided]
    direction = normalize_angle(direction).astype(np.float32)
    frame.direction = direction
    frame.confidence = confidence.astype(np.float32)
    frame.support_confidence = np.where(
        valid,
        confidence,
        np.clip(fallback_norm, 0.0, 1.0),
    ).astype(np.float32)
    frame.direction_source = source
    frame.corrected_direction = direction.copy()
    frame.direction_replaced = np.zeros(image.shape, dtype=bool)
    frame.replaced_from = np.full(image.shape, np.nan, dtype=np.float32)
    return direction, confidence, source


def direction_source_label(source: int) -> str:
    labels = {
        SOURCE_ESTIMATED: "estimated",
        SOURCE_ONE_SIDED: "one_sided_degraded",
        SOURCE_LOW_CONFIDENCE: "low_confidence_fallback",
        SOURCE_NO_SUPPORT: "no_valid_support_fallback",
    }
    return labels.get(int(source), "unknown")


def angular_histogram(angles: np.ndarray, weights: np.ndarray, bins: int = 18) -> list[dict[str, float]]:
    edges = np.linspace(0.0, math.pi, bins + 1)
    histogram, _ = np.histogram(
        angles,
        bins=edges,
        weights=weights,
        range=(0.0, math.pi),
    )
    total = float(np.sum(histogram)) + 1e-9
    return [
        {
            "angle_start_deg": float(math.degrees(edges[index])),
            "angle_end_deg": float(math.degrees(edges[index + 1])),
            "weight_fraction": float(histogram[index] / total),
        }
        for index in range(bins)
    ]
