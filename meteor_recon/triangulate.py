"""Ray triangulation, rejection logic and an independent reprojection solver."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np
from scipy.optimize import least_squares

from .camera import (
    camera_center,
    camera_rotation,
    pixel_angular_scale,
    project_point,
)


def _projection_matrix(camera: Mapping[str, Any]) -> np.ndarray:
    intrinsics = camera["intrinsics"]
    matrix_k = np.array(
        [
            [
                float(intrinsics["fx_px"]),
                0.0,
                float(intrinsics["cx_px"]),
            ],
            [
                0.0,
                float(intrinsics["fy_px"]),
                float(intrinsics["cy_px"]),
            ],
            [0.0, 0.0, 1.0],
        ],
        dtype=float,
    )
    rotation = camera_rotation(camera)
    center = camera_center(
        camera, np.asarray(camera["station_position_enu_m"], dtype=float)
    )
    extrinsic = np.column_stack((rotation.T, -(rotation.T @ center)))
    return matrix_k @ extrinsic


def _dlt_initial_point(
    uv_a: np.ndarray,
    uv_b: np.ndarray,
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
) -> np.ndarray:
    """Linear two-view initialization from projection matrices, independent
    of the ray closest-approach implementation."""

    rows = []
    for uv, camera in ((uv_a, camera_a), (uv_b, camera_b)):
        projection = _projection_matrix(camera)
        rows.append(float(uv[0]) * projection[2] - projection[0])
        rows.append(float(uv[1]) * projection[2] - projection[1])
    matrix = np.asarray(rows, dtype=float)
    _, _, vh = np.linalg.svd(matrix)
    homogeneous = vh[-1]
    if abs(float(homogeneous[3])) < 1e-12:
        return np.array([0.0, 0.0, 70000.0], dtype=float)
    return homogeneous[:3] / homogeneous[3]


def closest_ray_solution(
    center_a: np.ndarray,
    direction_a: np.ndarray,
    center_b: np.ndarray,
    direction_b: np.ndarray,
) -> dict[str, Any]:
    """Closed-form closest approach of two rays.

    Minimize |(C_A + s*d_A) - (C_B + t*d_B)| over ray parameters s,t.
    """

    center_a = np.asarray(center_a, dtype=float)
    center_b = np.asarray(center_b, dtype=float)
    direction_a = np.asarray(direction_a, dtype=float)
    direction_b = np.asarray(direction_b, dtype=float)
    direction_a = direction_a / np.linalg.norm(direction_a)
    direction_b = direction_b / np.linalg.norm(direction_b)
    design = np.column_stack((direction_a, -direction_b))
    parameters, _, _, _ = np.linalg.lstsq(design, center_b - center_a, rcond=None)
    s_a, s_b = float(parameters[0]), float(parameters[1])
    point_a = center_a + s_a * direction_a
    point_b = center_b + s_b * direction_b
    point = 0.5 * (point_a + point_b)
    miss_distance = float(np.linalg.norm(point_a - point_b))
    cosine = float(np.clip(np.dot(direction_a, direction_b), -1.0, 1.0))
    ray_angle_rad = float(np.arccos(cosine))
    return {
        "point_enu_m": point,
        "parameter_a_m": s_a,
        "parameter_b_m": s_b,
        "miss_distance_m": miss_distance,
        "ray_angle_rad": ray_angle_rad,
        "ray_angle_deg": float(np.rad2deg(ray_angle_rad)),
    }


def _depth_uncertainty(
    point: np.ndarray,
    center_a: np.ndarray,
    center_b: np.ndarray,
    direction_a: np.ndarray,
    direction_b: np.ndarray,
    sigma_angle_rad: float,
) -> dict[str, float]:
    mean_direction = direction_a + direction_b
    mean_norm = float(np.linalg.norm(mean_direction))
    if mean_norm == 0.0:
        mean_direction = direction_a
    else:
        mean_direction = mean_direction / mean_norm
    baseline = center_b - center_a
    baseline_perp = float(
        np.linalg.norm(baseline - np.dot(baseline, mean_direction) * mean_direction)
    )
    range_m = float(np.linalg.norm(point - center_a))
    if baseline_perp <= 1e-9:
        return {
            "range_m": range_m,
            "baseline_perpendicular_m": baseline_perp,
            "sigma_angle_rad": sigma_angle_rad,
            "depth_uncertainty_m": float("inf"),
            "relative_depth_uncertainty": float("inf"),
        }
    uncertainty = range_m * range_m * sigma_angle_rad / baseline_perp
    return {
        "range_m": range_m,
        "baseline_perpendicular_m": baseline_perp,
        "sigma_angle_rad": sigma_angle_rad,
        "depth_uncertainty_m": float(uncertainty),
        "relative_depth_uncertainty": float(uncertainty / max(range_m, 1e-9)),
    }


def triangulate_correspondence(
    *,
    point_id: str,
    time_s: float,
    uv_a: np.ndarray,
    uv_b: np.ndarray,
    direction_a: np.ndarray,
    direction_b: np.ndarray,
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
    min_parallax_deg: float = 0.35,
    max_reprojection_error_px: float = 4.0,
    pixel_sigma_px: float = 0.12,
) -> dict[str, Any]:
    center_a = camera_center(camera_a, np.asarray(camera_a["station_position_enu_m"]))
    center_b = camera_center(camera_b, np.asarray(camera_b["station_position_enu_m"]))
    solution = closest_ray_solution(center_a, direction_a, center_b, direction_b)
    point = solution["point_enu_m"]
    projected_a, in_front_a, _ = project_point(point, camera_a)
    projected_b, in_front_b, _ = project_point(point, camera_b)
    reprojection_a = (
        float(np.linalg.norm(projected_a - np.asarray(uv_a, dtype=float)))
        if np.isfinite(projected_a).all()
        else float("inf")
    )
    reprojection_b = (
        float(np.linalg.norm(projected_b - np.asarray(uv_b, dtype=float)))
        if np.isfinite(projected_b).all()
        else float("inf")
    )
    sigma_angle = pixel_sigma_px * (
        pixel_angular_scale(camera_a) + pixel_angular_scale(camera_b)
    )
    depth = _depth_uncertainty(
        point,
        center_a,
        center_b,
        np.asarray(direction_a, dtype=float),
        np.asarray(direction_b, dtype=float),
        sigma_angle,
    )
    rejection_reasons: list[str] = []
    if solution["parameter_a_m"] <= 0.0:
        rejection_reasons.append("negative_depth_station_A")
    if solution["parameter_b_m"] <= 0.0:
        rejection_reasons.append("negative_depth_station_B")
    if not in_front_a:
        rejection_reasons.append("behind_camera_A")
    if not in_front_b:
        rejection_reasons.append("behind_camera_B")
    if solution["ray_angle_deg"] < float(min_parallax_deg):
        rejection_reasons.append("parallax_too_small")
    if max(reprojection_a, reprojection_b) > float(max_reprojection_error_px):
        rejection_reasons.append("reprojection_error_exceeds_limit")
    accepted = len(rejection_reasons) == 0
    uncertainty = float(depth["depth_uncertainty_m"])
    relative_uncertainty = float(depth["relative_depth_uncertainty"])
    return {
        "point_id": point_id,
        "time_s": round(float(time_s), 12),
        "pixel_uv_station_A": [round(float(x), 9) for x in uv_a],
        "pixel_uv_station_B": [round(float(x), 9) for x in uv_b],
        "position_enu_m": [round(float(x), 6) for x in point],
        "ray_parameter_station_A_m": round(float(solution["parameter_a_m"]), 6),
        "ray_parameter_station_B_m": round(float(solution["parameter_b_m"]), 6),
        "ray_angle_deg": round(float(solution["ray_angle_deg"]), 9),
        "ray_miss_distance_m": round(float(solution["miss_distance_m"]), 6),
        "reprojection_error_station_A_px": round(reprojection_a, 9),
        "reprojection_error_station_B_px": round(reprojection_b, 9),
        "reprojection_error_rms_px": round(
            float(np.sqrt(0.5 * (reprojection_a**2 + reprojection_b**2))), 9
        ),
        "depth_range_m": round(float(depth["range_m"]), 6),
        "baseline_perpendicular_m": round(
            float(depth["baseline_perpendicular_m"]), 6
        ),
        "sigma_angle_rad": round(float(depth["sigma_angle_rad"]), 12),
        "depth_uncertainty_m": round(uncertainty, 6)
        if np.isfinite(uncertainty)
        else None,
        "relative_depth_uncertainty": round(relative_uncertainty, 12)
        if np.isfinite(relative_uncertainty)
        else None,
        "accepted": accepted,
        "rejection_reasons": rejection_reasons,
    }


def independent_triangulate_point(
    *,
    uv_a: np.ndarray,
    uv_b: np.ndarray,
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
    initial_point: np.ndarray | None = None,
) -> dict[str, Any]:
    """Independent solver: nonlinear minimization of pixel reprojection errors.

    This deliberately does not use the closed-form ray closest-approach code.
    It solves the same two-view geometry directly in image space with SciPy.
    """

    uv_a = np.asarray(uv_a, dtype=float)
    uv_b = np.asarray(uv_b, dtype=float)
    if initial_point is None:
        initial = _dlt_initial_point(uv_a, uv_b, camera_a, camera_b)
    else:
        initial = np.asarray(initial_point, dtype=float).copy()

    def residuals(point: np.ndarray) -> np.ndarray:
        uv_projected_a, _, _ = project_point(point, camera_a)
        uv_projected_b, _, _ = project_point(point, camera_b)
        if (
            not np.isfinite(uv_projected_a).all()
            or not np.isfinite(uv_projected_b).all()
        ):
            return np.full(4, 1e9, dtype=float)
        return np.concatenate((uv_projected_a - uv_a, uv_projected_b - uv_b))

    result = least_squares(
        residuals,
        initial,
        method="lm",
        xtol=1e-13,
        ftol=1e-13,
        gtol=1e-13,
        max_nfev=500,
    )
    point = np.asarray(result.x, dtype=float)
    residual_vector = residuals(point)
    return {
        "point_enu_m": [round(float(x), 6) for x in point],
        "initialization": "linear_dlt" if initial_point is None else "caller_supplied",
        "success": bool(result.success),
        "status": int(result.status),
        "message": str(result.message),
        "residual_vector_px": [round(float(x), 9) for x in residual_vector],
        "residual_rms_px": round(
            float(np.sqrt(np.mean(residual_vector**2))), 9
        ),
        "nfev": int(result.nfev),
        "optimality": round(float(result.optimality), 12),
    }


def compare_triangulation(
    primary_point: list[float] | np.ndarray,
    independent_point: list[float] | np.ndarray,
    *,
    tolerance_m: float = 1.0,
) -> dict[str, Any]:
    distance = float(
        np.linalg.norm(
            np.asarray(primary_point, dtype=float)
            - np.asarray(independent_point, dtype=float)
        )
    )
    return {
        "difference_m": round(distance, 9),
        "tolerance_m": round(float(tolerance_m), 9),
        "passed": bool(distance <= float(tolerance_m)),
    }
