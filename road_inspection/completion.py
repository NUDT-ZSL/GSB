from __future__ import annotations

import math

import numpy as np

from .direction import sobel_gradients
from .types import AnalysisParameters, FrameRecord
from .utils import (
    angle_distance,
    convolve_same,
    dilate_mask,
    gaussian_kernel,
    normalize_angle,
    sample_bilinear,
)


def boundary_edge_guidance(frame: FrameRecord) -> tuple[np.ndarray, np.ndarray]:
    image = frame.image.astype(np.float64) / 255.0
    gx, gy = sobel_gradients(image, frame.valid_mask)
    boundary = frame.boundary_mask
    normal = np.mod(np.arctan2(gy, gx), np.pi)
    edge_tangent = np.mod(normal + np.pi / 2.0, np.pi)
    magnitude = np.hypot(gx, gy)

    reliable = (frame.direction_source == 1) & frame.valid_mask
    texture_kernel = gaussian_kernel(6.0, 16)
    texture_weight = np.where(reliable, frame.confidence, 0.0)
    texture_sine = convolve_same(texture_weight * np.sin(2.0 * frame.direction), texture_kernel)
    texture_cosine = convolve_same(texture_weight * np.cos(2.0 * frame.direction), texture_kernel)
    texture_total = convolve_same(texture_weight, texture_kernel)
    texture_direction = np.mod(0.5 * np.arctan2(texture_sine, texture_cosine), np.pi)
    alignment = 0.5 + 0.5 * np.cos(2.0 * angle_distance(edge_tangent, texture_direction))
    alignment = np.where(texture_total > 1e-5, alignment, 0.0)

    valid_intensity = np.where(frame.valid_mask, image, np.inf)
    local_minimum = valid_intensity.copy()
    for dy in range(-4, 5):
        for dx in range(-4, 5):
            shifted = np.roll(np.roll(valid_intensity, dy, axis=0), dx, axis=1)
            local_minimum = np.minimum(local_minimum, shifted)
    dark_crack_edge = np.clip((0.39 - local_minimum) / 0.16, 0.0, 1.0)

    boundary_magnitude = magnitude[boundary]
    scale = float(np.percentile(boundary_magnitude, 72)) + 1e-6 if boundary_magnitude.size else 1.0
    edge_weight = np.where(
        boundary,
        np.clip(magnitude / scale, 0.0, 1.0) * alignment**3 * dark_crack_edge,
        0.0,
    )

    sigma = 4.5
    kernel = gaussian_kernel(sigma, 11)
    sine_sum = convolve_same(edge_weight * np.sin(2.0 * edge_tangent), kernel)
    cosine_sum = convolve_same(edge_weight * np.cos(2.0 * edge_tangent), kernel)
    total = convolve_same(edge_weight, kernel)
    guide_strength = np.hypot(sine_sum, cosine_sum) / np.maximum(total, 1e-8)
    guide_angle = np.mod(0.5 * np.arctan2(sine_sum, cosine_sum), np.pi)
    guide_angle[total < 1e-6] = 0.0
    return guide_angle.astype(np.float32), np.clip(guide_strength, 0.0, 1.0).astype(np.float32)


def apply_edge_continuity_constraint(
    frame: FrameRecord, parameters: AnalysisParameters
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    missing = frame.missing_mask
    guide_angle, guide_strength = boundary_edge_guidance(frame)
    candidate = frame.direction.copy()
    tolerance = math.radians(max(0.0, float(parameters.edge_tolerance_deg)))
    difference = angle_distance(candidate, guide_angle)
    enough_support = guide_strength >= 0.48
    near_boundary = dilate_mask(frame.boundary_mask, 3) & missing
    replace = (
        missing
        & near_boundary
        & enough_support
        & (difference > tolerance)
    )
    replaced_from = np.full(candidate.shape, np.nan, dtype=np.float32)
    replaced_from[replace] = candidate[replace]
    corrected = candidate.copy()
    corrected[replace] = guide_angle[replace]
    corrected = normalize_angle(corrected).astype(np.float32)
    frame.corrected_direction = corrected
    frame.direction_replaced = replace
    frame.replaced_from = replaced_from
    frame.replacement_count = int(np.count_nonzero(replace))
    return corrected, replace, replaced_from


def _normalised_initial_fill(frame: FrameRecord) -> np.ndarray:
    image = frame.image.astype(np.float64) / 255.0
    valid = frame.valid_mask.astype(np.float64)
    kernel = gaussian_kernel(10.0, 26)
    numerator = convolve_same(image * valid, kernel)
    denominator = convolve_same(valid, kernel)
    global_mean = float(np.sum(image * valid) / max(1.0, np.sum(valid)))
    filled = np.where(denominator > 1e-7, numerator / np.maximum(denominator, 1e-8), global_mean)
    result = image.copy()
    result[~frame.valid_mask] = filled[~frame.valid_mask]
    return result


def anisotropic_diffusion(
    frame: FrameRecord, parameters: AnalysisParameters
) -> np.ndarray:
    strength = float(np.clip(parameters.diffusion_strength, 0.1, 3.0))
    half_span = int(round(3.0 + 5.0 * strength))
    iterations = int(round(9.0 + 7.0 * strength))
    relaxation = float(np.clip(0.28 + 0.18 * strength, 0.30, 0.88))

    missing = frame.missing_mask
    original = frame.image.astype(np.float64) / 255.0
    completed = _normalised_initial_fill(frame)
    rows, columns = np.nonzero(missing)
    if rows.size == 0:
        frame.repaired = original.astype(np.float32)
        return frame.repaired

    corrected = frame.corrected_direction.astype(np.float64)
    cosine = np.cos(corrected[rows, columns])
    sine = np.sin(corrected[rows, columns])
    parallel_offsets = np.arange(-half_span, half_span + 1, dtype=np.float64)
    perpendicular_offsets = np.array([-1.0, 0.0, 1.0], dtype=np.float64)
    parallel_sigma = max(1.2, half_span / 2.6)
    perpendicular_sigma = 0.52

    samples = []
    weights = []
    for parallel in parallel_offsets:
        parallel_weight = math.exp(-(parallel**2) / (2.0 * parallel_sigma**2))
        for perpendicular in perpendicular_offsets:
            perpendicular_weight = math.exp(
                -(perpendicular**2) / (2.0 * perpendicular_sigma**2)
            )
            ys = rows + parallel * sine + perpendicular * cosine
            xs = columns + parallel * cosine - perpendicular * sine
            samples.append((ys, xs))
            weights.append(parallel_weight * perpendicular_weight)
    weight_array = np.asarray(weights, dtype=np.float64)
    weight_array /= weight_array.sum()

    for _ in range(iterations):
        averaged = np.zeros(rows.size, dtype=np.float64)
        for (ys, xs), weight in zip(samples, weight_array):
            averaged += weight * sample_bilinear(completed, ys, xs)
        current = completed[rows, columns]
        updated = current * (1.0 - relaxation) + averaged * relaxation
        completed[rows, columns] = updated
        completed[frame.valid_mask] = original[frame.valid_mask]

    frame.repaired = np.clip(completed, 0.0, 1.0).astype(np.float32)
    return frame.repaired


def complete_frame(
    frame: FrameRecord, parameters: AnalysisParameters
) -> dict[str, object]:
    corrected, replace, replaced_from = apply_edge_continuity_constraint(frame, parameters)
    repaired = anisotropic_diffusion(frame, parameters)
    return {
        "frame_id": frame.frame_id,
        "missing_pixels": int(np.count_nonzero(frame.missing_mask)),
        "replacement_pixels": int(np.count_nonzero(replace)),
        "replacement_ratio": float(
            np.count_nonzero(replace) / max(1, np.count_nonzero(frame.missing_mask))
        ),
        "corrected_direction": corrected,
        "direction_replaced": replace,
        "replaced_from": replaced_from,
        "repaired": repaired,
    }
