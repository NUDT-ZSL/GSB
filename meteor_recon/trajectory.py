"""Atmospheric trajectory line fitting and radiant conversion."""

from __future__ import annotations

from typing import Any

import numpy as np


def _unit(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm == 0.0:
        raise ValueError("trajectory direction is zero")
    return np.asarray(vector, dtype=float) / norm


def enu_direction_to_azimuth_altitude(direction: np.ndarray) -> tuple[float, float]:
    """Azimuth clockwise from north in [0,360), altitude above horizon."""

    direction = _unit(direction)
    azimuth = float(np.rad2deg(np.arctan2(direction[0], direction[1])) % 360.0)
    altitude = float(np.rad2deg(np.arcsin(np.clip(direction[2], -1.0, 1.0))))
    return azimuth, altitude


def fit_trajectory(
    points: list[dict[str, Any]],
    *,
    residual_rms_limit_m: float = 80.0,
    minimum_points: int = 4,
) -> dict[str, Any]:
    accepted = [point for point in points if point.get("accepted")]
    if len(accepted) < minimum_points:
        return {
            "fitted": False,
            "trusted": False,
            "point_count_used": len(accepted),
            "failure_reason": "insufficient_accepted_points",
        }
    times = np.asarray([float(point["time_s"]) for point in accepted], dtype=float)
    positions = np.asarray([point["position_enu_m"] for point in accepted], dtype=float)
    t0 = float(times.min())
    relative_times = times - t0
    design = np.column_stack((np.ones_like(relative_times), relative_times))
    coefficients, _, _, _ = np.linalg.lstsq(design, positions, rcond=None)
    anchor = coefficients[0]
    velocity = coefficients[1]
    fitted_positions = design @ coefficients
    residuals = positions - fitted_positions
    per_point_error = np.linalg.norm(residuals, axis=1)
    residual_rms = float(np.sqrt(np.mean(per_point_error**2)))
    velocity_norm = float(np.linalg.norm(velocity))
    if velocity_norm <= 1e-9:
        return {
            "fitted": False,
            "trusted": False,
            "point_count_used": len(accepted),
            "failure_reason": "zero_velocity_direction",
        }
    velocity_unit = velocity / velocity_norm
    radiant_direction = -velocity_unit
    radiant_azimuth, radiant_altitude = enu_direction_to_azimuth_altitude(
        radiant_direction
    )
    velocity_azimuth, velocity_altitude = enu_direction_to_azimuth_altitude(
        velocity_unit
    )
    trusted = bool(residual_rms <= float(residual_rms_limit_m))
    return {
        "fitted": True,
        "trusted": trusted,
        "trust_failure_reason": (
            None if trusted else "trajectory_fit_residual_too_large"
        ),
        "point_count_used": len(accepted),
        "fit_epoch_time_s": round(t0, 12),
        "anchor_position_enu_m": [round(float(x), 6) for x in anchor],
        "velocity_enu_mps": [round(float(x), 6) for x in velocity],
        "velocity_magnitude_mps": round(velocity_norm, 6),
        "velocity_direction_unit_enu": [
            round(float(x), 12) for x in velocity_unit
        ],
        "atmospheric_entry_direction_unit_enu": [
            round(float(x), 12) for x in velocity_unit
        ],
        "radiant_direction_unit_enu": [
            round(float(x), 12) for x in radiant_direction
        ],
        "radiant_azimuth_deg": round(radiant_azimuth, 9),
        "radiant_altitude_deg": round(radiant_altitude, 9),
        "velocity_azimuth_deg": round(velocity_azimuth, 9),
        "velocity_altitude_deg": round(velocity_altitude, 9),
        "fit_residual_rms_m": round(residual_rms, 6),
        "fit_residual_max_m": round(float(per_point_error.max()), 6),
        "fit_residual_rms_limit_m": round(float(residual_rms_limit_m), 6),
        "per_point_fit_residual_m": [
            {
                "point_id": point["point_id"],
                "residual_m": round(float(error), 6),
            }
            for point, error in zip(accepted, per_point_error, strict=True)
        ],
    }
