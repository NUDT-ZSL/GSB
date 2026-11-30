"""Quality measurements used by the verification report."""

from __future__ import annotations

from typing import Any

import numpy as np

from .imageops import (
    boundary,
    connected_components,
    dilate,
    grayscale,
)


def _edge_distances(points: np.ndarray, targets: np.ndarray) -> np.ndarray:
    if len(points) == 0 or len(targets) == 0:
        return np.full(len(points), np.nan, dtype=np.float64)
    difference = points[:, None, :] - targets[None, :, :]
    return np.sqrt(np.min(np.sum(difference * difference, axis=-1), axis=1))


def _uniform(image: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return image.astype(np.float64, copy=True)
    result = image.astype(np.float64)
    for axis in (0, 1):
        pad = [(0, 0)] * result.ndim
        pad[axis] = (radius, radius)
        padded = np.pad(result, pad, mode="symmetric")
        summed = np.zeros_like(result)
        for offset in range(2 * radius + 1):
            summed += np.take(
                padded,
                np.arange(offset, offset + result.shape[axis]),
                axis=axis,
            )
        result = summed / float(2 * radius + 1)
    return result


def structural_similarity(
    actual: np.ndarray,
    reference: np.ndarray,
    valid: np.ndarray,
    *,
    radius: int = 3,
) -> float:
    if actual.shape != reference.shape or actual.shape[:2] != valid.shape:
        raise ValueError("SSIM inputs must share image and mask dimensions")
    x = grayscale(actual)
    y = grayscale(reference)
    c1 = 0.01**2
    c2 = 0.03**2
    mu_x = _uniform(x, radius)
    mu_y = _uniform(y, radius)
    var_x = np.maximum(_uniform(x * x, radius) - mu_x * mu_x, 0.0)
    var_y = np.maximum(_uniform(y * y, radius) - mu_y * mu_y, 0.0)
    cov = _uniform(x * y, radius) - mu_x * mu_y
    numerator = (2.0 * mu_x * mu_y + c1) * (2.0 * cov + c2)
    denominator = (mu_x * mu_x + mu_y * mu_y + c1) * (var_x + var_y + c2)
    score_map = numerator / np.maximum(denominator, 1e-12)
    selected = valid.astype(bool)
    if not np.any(selected):
        return float("nan")
    return float(np.mean(score_map[selected]))


def ssim_map(
    actual: np.ndarray,
    reference: np.ndarray,
    *,
    radius: int = 3,
) -> np.ndarray:
    x = grayscale(actual)
    y = grayscale(reference)
    c1 = 0.01**2
    c2 = 0.03**2
    mu_x = _uniform(x, radius)
    mu_y = _uniform(y, radius)
    var_x = np.maximum(_uniform(x * x, radius) - mu_x * mu_x, 0.0)
    var_y = np.maximum(_uniform(y * y, radius) - mu_y * mu_y, 0.0)
    cov = _uniform(x * y, radius) - mu_x * mu_y
    numerator = (2.0 * mu_x * mu_y + c1) * (2.0 * cov + c2)
    denominator = (mu_x * mu_x + mu_y * mu_y + c1) * (var_x + var_y + c2)
    return numerator / np.maximum(denominator, 1e-12)


def _estimated_mark_mask(image: np.ndarray, support: np.ndarray) -> np.ndarray:
    luma = grayscale(image)
    saturation = (
        np.max(image, axis=-1) - np.min(image, axis=-1)
    ) / np.maximum(np.mean(image, axis=-1), 1e-6)
    return (luma >= 0.58) & (saturation <= 0.24) & support


def marking_edge_statistics(
    clear_image: np.ndarray,
    truth_labels: np.ndarray,
    valid: np.ndarray,
    object_names: dict[int, str],
) -> dict[str, Any]:
    luma = grayscale(clear_image)
    saturation = (
        np.max(clear_image, axis=-1) - np.min(clear_image, axis=-1)
    ) / np.maximum(np.mean(clear_image, axis=-1), 1e-6)
    all_marks = (luma >= 0.58) & (saturation <= 0.24) & valid
    object_records: list[dict[str, Any]] = []
    for object_id, name in sorted(object_names.items()):
        truth = (truth_labels == object_id) & valid
        if int(truth.sum()) < 3:
            continue
        truth_components, truth_component_count = connected_components(truth)
        all_deviations: list[np.ndarray] = []
        estimated_count = 0
        component_records: list[dict[str, Any]] = []
        for component_id in range(1, truth_component_count + 1):
            component = truth_components == component_id
            if int(component.sum()) < 3:
                continue
            support = dilate(component, 2)
            estimated_raw = all_marks & support
            estimated_map, estimated_component_count = connected_components(
                estimated_raw
            )
            estimated = np.zeros_like(estimated_raw)
            for estimate_id in range(1, estimated_component_count + 1):
                estimate_component = estimated_map == estimate_id
                if np.any(component & estimate_component):
                    estimated |= estimate_component
            estimated_count += int(estimated.sum())
            truth_edge = boundary(component)
            estimated_edge = boundary(estimated)
            if np.any(truth_edge) and np.any(estimated_edge):
                truth_points = np.argwhere(truth_edge).astype(np.float64)
                estimated_points = np.argwhere(estimated_edge).astype(np.float64)
                truth_to_est = _edge_distances(truth_points, estimated_points)
                est_to_truth = _edge_distances(estimated_points, truth_points)
                deviations = np.concatenate([truth_to_est, est_to_truth])
                all_deviations.append(deviations)
                component_records.append(
                    {
                        "component_id": component_id,
                        "truth_pixel_count": int(component.sum()),
                        "estimated_pixel_count": int(estimated.sum()),
                        "mean_edge_deviation_px": float(
                            np.mean(deviations)
                        ),
                        "max_edge_deviation_px": float(np.max(deviations)),
                    }
                )
            else:
                all_deviations.append(np.array([999999.0], dtype=np.float64))
                component_records.append(
                    {
                        "component_id": component_id,
                        "truth_pixel_count": int(component.sum()),
                        "estimated_pixel_count": int(estimated.sum()),
                        "mean_edge_deviation_px": 999999.0,
                        "max_edge_deviation_px": 999999.0,
                    }
                )
        if all_deviations:
            deviations = np.concatenate(all_deviations)
            mean_deviation = float(np.mean(deviations))
            p95 = float(np.percentile(deviations, 95))
            maximum = float(np.max(deviations))
        else:
            mean_deviation = 0.0
            p95 = 0.0
            maximum = 0.0
        object_records.append(
            {
                "object_id": int(object_id),
                "object_name": name,
                "truth_pixel_count": int(truth.sum()),
                "estimated_pixel_count": estimated_count,
                "mean_edge_deviation_px": mean_deviation,
                "p95_edge_deviation_px": p95,
                "max_edge_deviation_px": maximum,
                "components": component_records,
            }
        )
    finite_means = [
        record["mean_edge_deviation_px"]
        for record in object_records
        if np.isfinite(record["mean_edge_deviation_px"])
    ]
    finite_max = [
        record["max_edge_deviation_px"]
        for record in object_records
        if np.isfinite(record["max_edge_deviation_px"])
    ]
    return {
        "objects": object_records,
        "mean_edge_deviation_px": (
            float(np.mean(finite_means)) if finite_means else float("nan")
        ),
        "max_edge_deviation_px": (
            float(np.max(finite_max)) if finite_max else float("nan")
        ),
    }


def reflection_suppression_ratio(
    observations: np.ndarray,
    estimated_specular_mask: np.ndarray,
    original_view: np.ndarray,
    clear_view: np.ndarray,
    diffuse_luma: np.ndarray,
    valid: np.ndarray,
) -> float:
    selected = valid & estimated_specular_mask
    if not np.any(selected):
        return 1.0
    original_luma = grayscale(original_view)
    clear_luma = grayscale(clear_view)
    before = np.maximum(original_luma - diffuse_luma, 0.0)
    after = np.maximum(clear_luma - diffuse_luma, 0.0)
    energy_before = float(np.sum(before[selected]))
    energy_after = float(np.sum(after[selected]))
    if energy_before <= 1e-9:
        return 1.0
    return float(np.clip(1.0 - energy_after / energy_before, 0.0, 1.0))
