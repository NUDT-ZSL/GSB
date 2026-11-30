"""Marker detection, radial/homography fitting and geometric correction."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import (
    BusinessError,
    E_GEOMETRY_FIT_FAILED,
    E_MARKER_DETECTION_FAILED,
)
from .imaging import bilinear_sample, gaussian_blur
from .generator import distort_points, undistort_points


@dataclass
class GeometryResult:
    homography: np.ndarray
    radial_coefficient: float
    distortion_center: tuple[float, float]
    markers_raw: dict[str, list[float]]
    markers_corrected_geometry: dict[str, list[float]]
    parameters: dict[str, Any]
    metrics: dict[str, Any]


def detect_marker_centroids(
    image: np.ndarray,
    expected: dict[str, tuple[float, float]],
    search_radius: float,
    config: dict[str, Any],
) -> dict[str, list[float]]:
    array = np.asarray(image, dtype=np.float64)
    height, width = array.shape
    smooth = gaussian_blur(array, float(config.get("marker_smooth_sigma", 1.0)))
    marker_radius = float(config.get("marker_radius", 5.0))
    minimum_contrast = float(config.get("marker_min_contrast", 0.07))
    results: dict[str, list[float]] = {}
    for marker_id, (expected_x, expected_y) in expected.items():
        x0 = max(0, int(math.floor(expected_x - search_radius)))
        x1 = min(width, int(math.ceil(expected_x + search_radius)) + 1)
        y0 = max(0, int(math.floor(expected_y - search_radius)))
        y1 = min(height, int(math.ceil(expected_y + search_radius)) + 1)
        window = smooth[y0:y1, x0:x1]
        if window.size == 0:
            raise BusinessError(
                E_MARKER_DETECTION_FAILED,
                "Marker search window is empty.",
                {"marker": marker_id},
            )
        peak_index = int(np.argmax(window))
        peak_y, peak_x = np.unravel_index(peak_index, window.shape)
        peak_x += x0
        peak_y += y0
        radius = int(math.ceil(marker_radius + 7.0))
        cx0 = max(0, peak_x - radius)
        cx1 = min(width, peak_x + radius + 1)
        cy0 = max(0, peak_y - radius)
        cy1 = min(height, peak_y + radius + 1)
        patch = smooth[cy0:cy1, cx0:cx1]
        border = np.concatenate(
            [patch[0, :], patch[-1, :], patch[:, 0], patch[:, -1]]
        )
        background = float(np.median(border))
        contrast = float(patch.max() - background)
        if contrast < minimum_contrast:
            raise BusinessError(
                E_MARKER_DETECTION_FAILED,
                "Alignment marker contrast is too low.",
                {"marker": marker_id, "contrast": contrast},
            )
        yy, xx = np.mgrid[cy0:cy1, cx0:cx1]
        threshold = background + max(
            minimum_contrast, 0.28 * max(contrast, minimum_contrast)
        )
        weights = np.maximum(patch - threshold, 0.0)
        total = float(weights.sum())
        if total <= 1e-12:
            raise BusinessError(
                E_MARKER_DETECTION_FAILED,
                "Marker centroid has no weighted support.",
                {"marker": marker_id},
            )
        measured_x = float(np.sum(weights * xx) / total)
        measured_y = float(np.sum(weights * yy) / total)
        results[marker_id] = [measured_x, measured_y]
    return results


def _apply_homography(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=np.float64)
    homogeneous = np.column_stack((points, np.ones(len(points))))
    transformed = homogeneous @ matrix.T
    return transformed[:, :2] / transformed[:, 2:3]


def solve_similarity(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    src = np.asarray(src, dtype=np.float64)
    dst = np.asarray(dst, dtype=np.float64)
    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_centered = src - src_mean
    dst_centered = dst - dst_mean
    covariance = dst_centered.T @ src_centered / max(len(src), 1)
    u, singular, vt = np.linalg.svd(covariance)
    correction = np.eye(2)
    if np.linalg.det(u @ vt) < 0:
        correction[1, 1] = -1.0
    rotation = u @ correction @ vt
    variance = float(np.mean(np.sum(src_centered**2, axis=1)))
    scale = float(np.trace(np.diag(singular) @ correction) / max(variance, 1e-12))
    translation = dst_mean - scale * (rotation @ src_mean)
    matrix = np.eye(3, dtype=np.float64)
    matrix[:2, :2] = scale * rotation
    matrix[:2, 2] = translation
    return matrix


def solve_homography(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    src = np.asarray(src, dtype=np.float64)
    dst = np.asarray(dst, dtype=np.float64)
    if len(src) != len(dst) or len(src) < 4:
        raise BusinessError(
            E_GEOMETRY_FIT_FAILED,
            "At least four point correspondences are required for a homography.",
            {"correspondence_count": len(src)},
        )
    rows: list[list[float]] = []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([-x, -y, -1.0, 0.0, 0.0, 0.0, u * x, u * y, u])
        rows.append([0.0, 0.0, 0.0, -x, -y, -1.0, v * x, v * y, v])
    matrix_a = np.asarray(rows, dtype=np.float64)
    _, _, vt = np.linalg.svd(matrix_a)
    homography = vt[-1].reshape(3, 3)
    if abs(homography[2, 2]) > 1e-12:
        homography /= homography[2, 2]
    if not np.all(np.isfinite(homography)):
        raise BusinessError(
            E_GEOMETRY_FIT_FAILED, "Homography solution is not finite."
        )
    return homography


def _residual_rms(src: np.ndarray, dst: np.ndarray, matrix: np.ndarray) -> float:
    transformed = _apply_homography(src, matrix)
    error = transformed - dst
    return float(np.sqrt(np.mean(np.sum(error * error, axis=1))))


def estimate_radial_and_homography(
    markers_raw: dict[str, list[float]],
    markers_layout: dict[str, list[float]],
    width: int,
    height: int,
    config: dict[str, Any],
) -> tuple[float, np.ndarray, dict[str, Any]]:
    ids = sorted(markers_raw)
    if len(ids) != 4:
        raise BusinessError(
            E_GEOMETRY_FIT_FAILED,
            "The geometry model requires exactly four alignment markers.",
            {"marker_count": len(ids)},
        )
    source = np.asarray([markers_raw[marker_id] for marker_id in ids], dtype=np.float64)
    target = np.asarray([markers_layout[marker_id] for marker_id in ids], dtype=np.float64)
    center = ((width - 1) * 0.5, (height - 1) * 0.5)
    k_min = float(config.get("radial_k_min", -0.12))
    k_max = float(config.get("radial_k_max", 0.12))
    k_step = float(config.get("radial_k_step", 0.002))
    candidates = np.arange(k_min, k_max + 0.5 * k_step, k_step)
    best: tuple[float, float, np.ndarray] | None = None
    for coefficient in candidates:
        undistorted = undistort_points(source, center, float(coefficient), width, height)
        similarity = solve_similarity(undistorted, target)
        score = _residual_rms(undistorted, target, similarity)
        if best is None or score < best[0]:
            best = (score, float(coefficient), similarity)
    if best is None:
        raise BusinessError(
            E_GEOMETRY_FIT_FAILED, "Radial coefficient search produced no solution."
        )
    similarity_score, coefficient, _ = best
    undistorted = undistort_points(source, center, coefficient, width, height)
    homography = solve_homography(undistorted, target)
    full_score = _residual_rms(undistorted, target, homography)
    diagnostics = {
        "marker_ids": ids,
        "radial_distortion_center": list(center),
        "radial_coefficient": coefficient,
        "radial_search": [k_min, k_max, k_step],
        "similarity_residual_rms_px": similarity_score,
        "homography_fit_residual_rms_px": full_score,
        "homography_matrix": homography.tolist(),
        "identifiability_note": (
            "Four correspondences fix eight homography equations. The single radial "
            "coefficient is therefore solved under a centered-similarity stage before "
            "the final full homography refinement."
        ),
    }
    return coefficient, homography, diagnostics


def warp_to_canonical(
    image: np.ndarray,
    homography: np.ndarray,
    radial_coefficient: float,
    distortion_center: tuple[float, float],
    output_shape: tuple[int, int],
) -> np.ndarray:
    height, width = output_shape
    yy, xx = np.mgrid[0:height, 0:width]
    target = np.column_stack((xx.ravel(), yy.ravel())).astype(np.float64)
    inverse = np.linalg.inv(homography)
    camera_points = _apply_homography(target, inverse)
    raw_points = distort_points(
        camera_points,
        distortion_center,
        radial_coefficient,
        width,
        height,
    )
    padding = 40
    padded = np.pad(np.asarray(image, dtype=np.float64), padding, mode="edge")
    sampled = bilinear_sample(
        padded,
        raw_points[:, 0] + padding,
        raw_points[:, 1] + padding,
    )
    return sampled.reshape(height, width)


def correct_geometry(
    image: np.ndarray,
    raw_markers: dict[str, list[float]],
    layout_markers: dict[str, tuple[float, float]],
    config: dict[str, Any],
) -> GeometryResult:
    height, width = image.shape
    coefficient, homography, diagnostics = estimate_radial_and_homography(
        raw_markers, layout_markers, width, height, config
    )
    corrected = warp_to_canonical(
        image,
        homography,
        coefficient,
        tuple(diagnostics["radial_distortion_center"]),
        (height, width),
    )
    residual_search = float(config.get("marker_residual_search_radius", 9.0))
    corrected_markers = detect_marker_centroids(
        corrected,
        layout_markers,
        residual_search,
        config,
    )
    errors = np.asarray(
        [
            (
                corrected_markers[marker_id][0] - layout_markers[marker_id][0],
                corrected_markers[marker_id][1] - layout_markers[marker_id][1],
            )
            for marker_id in sorted(layout_markers)
        ],
        dtype=np.float64,
    )
    measured_rms = float(np.sqrt(np.mean(np.sum(errors * errors, axis=1))))
    measured_max = float(np.max(np.hypot(errors[:, 0], errors[:, 1])))
    parameters = {
        "model": "radial_distortion_then_homography",
        "radial_coefficient": coefficient,
        "distortion_center": diagnostics["radial_distortion_center"],
        "homography": diagnostics["homography_matrix"],
    }
    metrics = {
        "fit_residual_rms_px": diagnostics["homography_fit_residual_rms_px"],
        "marker_residual_rms_px": measured_rms,
        "marker_residual_max_px": measured_max,
        "marker_residuals_px": {
            marker_id: list(errors[index])
            for index, marker_id in enumerate(sorted(layout_markers))
        },
        "corrected_marker_centroids": corrected_markers,
        "layout_marker_centroids": {
            marker_id: list(point) for marker_id, point in layout_markers.items()
        },
        "residual_limit_px": float(config.get("marker_residual_limit_px", 1.0)),
        "pass": bool(measured_rms <= float(config.get("marker_residual_limit_px", 1.0))),
    }
    metrics.update(
        {
            "radial_search": diagnostics["radial_search"],
            "similarity_residual_rms_px": diagnostics["similarity_residual_rms_px"],
            "identifiability_note": diagnostics["identifiability_note"],
        }
    )
    return GeometryResult(
        homography=homography,
        radial_coefficient=coefficient,
        distortion_center=tuple(diagnostics["radial_distortion_center"]),
        markers_raw=raw_markers,
        markers_corrected_geometry=corrected_markers,
        parameters=parameters,
        metrics=metrics,
    )


def marker_brightness_stability(
    raw: np.ndarray,
    flat_fielded: np.ndarray,
    expected: dict[str, tuple[float, float]],
    config: dict[str, Any],
) -> dict[str, Any]:
    search_radius = float(config.get("marker_raw_search_radius", 34.0))
    raw_centroids = detect_marker_centroids(raw, expected, search_radius, config)
    corrected_centroids = detect_marker_centroids(
        flat_fielded, expected, search_radius, config
    )
    shifts = {
        marker_id: [
            corrected_centroids[marker_id][0] - raw_centroids[marker_id][0],
            corrected_centroids[marker_id][1] - raw_centroids[marker_id][1],
        ]
        for marker_id in sorted(expected)
    }
    magnitudes = [
        math.hypot(values[0], values[1]) for values in shifts.values()
    ]
    max_shift = float(max(magnitudes))
    limit = float(config.get("marker_centroid_shift_limit_px", 0.20))
    return {
        "raw_centroids": raw_centroids,
        "flat_field_centroids": corrected_centroids,
        "centroid_shift_px": shifts,
        "max_centroid_shift_px": max_shift,
        "limit_px": limit,
        "pass": bool(max_shift <= limit),
        "conclusion": (
            "Flat-field brightness correction does not materially move marker centroids."
            if max_shift <= limit
            else "Marker centroids are sensitive to brightness correction."
        ),
    }


def project_markers(
    markers_raw: dict[str, list[float]],
    coefficient: float,
    homography: np.ndarray,
    distortion_center: tuple[float, float],
    width: int,
    height: int,
) -> dict[str, list[float]]:
    ids = sorted(markers_raw)
    source = np.asarray([markers_raw[marker_id] for marker_id in ids], dtype=np.float64)
    undistorted = undistort_points(source, distortion_center, coefficient, width, height)
    projected = _apply_homography(undistorted, homography)
    return {
        marker_id: projected[index].tolist()
        for index, marker_id in enumerate(ids)
    }

