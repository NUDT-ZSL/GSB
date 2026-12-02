"""Angle wrapping, attitude solving and error statistics."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np


def wrap_deg(value: float | np.ndarray) -> float | np.ndarray:
    """Wrap angle(s) into [-180, 180)."""

    return (np.asarray(value, dtype=np.float64) + 180.0) % 360.0 - 180.0


def normalize_angle(value: float) -> tuple[float, bool, float]:
    """Return normalized angle, whether wrapping occurred, and raw value."""

    raw = float(value)
    normalized = float(wrap_deg(raw))
    changed = abs(normalized - raw) > 1e-9
    return normalized, changed, raw


def angular_difference_deg(a: float | np.ndarray, b: float | np.ndarray) -> float | np.ndarray:
    """Shortest wrapped difference ``a - b`` in degrees."""

    return wrap_deg(np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64))


def angle_stats(errors_deg: Iterable[float]) -> dict[str, Any]:
    """Compute wrapped angular error statistics from per-frame signed errors."""

    values = np.asarray(list(errors_deg), dtype=np.float64)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return {
            "count": 0,
            "mean_deg": None,
            "mae_deg": None,
            "rms_deg": None,
            "p95_abs_deg": None,
            "max_abs_deg": None,
            "circular_mean_deg": None,
        }
    values = np.asarray(wrap_deg(values), dtype=np.float64)
    abs_values = np.abs(values)
    circular_mean = math.degrees(
        math.atan2(float(np.mean(np.sin(np.radians(values)))), float(np.mean(np.cos(np.radians(values)))))
    )
    return {
        "count": int(values.size),
        "mean_deg": float(np.mean(values)),
        "mae_deg": float(np.mean(abs_values)),
        "rms_deg": float(np.sqrt(np.mean(values**2))),
        "p95_abs_deg": float(np.percentile(abs_values, 95)),
        "max_abs_deg": float(np.max(abs_values)),
        "circular_mean_deg": float(wrap_deg(circular_mean)),
    }


def solve_attitude(
    tracking: dict[str, Any],
    calibration: dict[str, Any],
    attitude_model: dict[str, Any],
    *,
    frame_index: int,
) -> dict[str, Any] | None:
    """Solve roll/pitch/yaw from a tracked frame.

    The factory geometry defines three calibrated observables:

    * horizon/reference-line slope -> roll;
    * rigid fiducial-axis rotation minus line slope -> yaw;
    * body-centre offset from the line -> pitch.

    The inverse of each generator equation is used, with the focal length and
    principal point from the calibration record.  Angles are unwrapped through
    the shortest-angle statistic function.
    """

    if tracking.get("status") != "tracked" or not tracking.get("ok"):
        return None
    match = tracking.get("match") or {}
    line = tracking.get("line") or {}
    if not match.get("ok") or not line.get("ok"):
        return None

    fx = float(calibration["fx"])
    fy = float(calibration["fy"])
    body_center = np.asarray(match["body_center"], dtype=np.float64)
    line_slope = float(line["line_slope"])
    line_intercept = float(line["line_intercept"])
    line_y_at_center = line_slope * body_center[0] + line_intercept

    roll = float(math.degrees(math.atan(line_slope)))
    theta_raw = float(match["theta_deg"])
    yaw_raw = theta_raw - roll
    yaw, yaw_wrapped, yaw_before_wrap = normalize_angle(yaw_raw)
    theta_normalized, theta_wrapped, theta_before_wrap = normalize_angle(theta_raw)

    body_gain = float(attitude_model.get("body_pitch_gain", 1.0))
    line_gain = float(attitude_model.get("line_pitch_gain", 0.0))
    baseline_delta = float(attitude_model["body_center_base_px"][1]) - float(
        attitude_model["line_intercept_base_px"]
    )
    gain_px = fy * (body_gain - line_gain)
    relative_offset = body_center[1] - line_y_at_center
    pitch_rad = math.atan2(relative_offset - baseline_delta, gain_px)
    pitch = float(math.degrees(pitch_rad))

    return {
        "status": "solved",
        "method": "calibrated_line_fiducial_rigid_fit",
        "roll_deg": _round(roll, 5),
        "pitch_deg": _round(pitch, 5),
        "yaw_deg": _round(yaw, 5),
        "yaw_wrapped": bool(yaw_wrapped),
        "yaw_before_wrap_deg": _round(yaw_before_wrap, 5),
        "theta_deg": _round(theta_normalized, 5),
        "theta_wrapped": bool(theta_wrapped),
        "theta_before_wrap_deg": _round(theta_before_wrap, 5),
        "fit_residual_px": float(match.get("rms_residual_px", 0.0)),
        "line_rms_residual_px": float(line.get("rms_residual_px", 0.0)),
        "solve_evidence": {
            "line_slope": _round(line_slope, 8),
            "body_center_px": [_round(body_center[0], 4), _round(body_center[1], 4)],
            "line_y_at_body_center_px": _round(line_y_at_center, 4),
            "relative_body_line_offset_px": _round(relative_offset, 4),
            "baseline_delta_px": _round(baseline_delta, 4),
            "pitch_gain_px": _round(gain_px, 4),
            "focal_x_px": _round(fx, 4),
            "focal_y_px": _round(fy, 4),
            "yaw_equation": "wrap(theta - roll)",
            "pitch_equation": "atan2(body_y-line_y-baseline_delta, fy*(body_gain-line_gain))",
        },
    }


def pose_truth_errors(
    estimate: dict[str, Any] | None,
    truth: dict[str, Any],
) -> dict[str, Any] | None:
    if not estimate:
        return None
    roll_error = float(wrap_deg(float(estimate["roll_deg"]) - float(truth["roll_deg"])))
    pitch_error = float(wrap_deg(float(estimate["pitch_deg"]) - float(truth["pitch_deg"])))
    yaw_error = float(wrap_deg(float(estimate["yaw_deg"]) - float(truth["yaw_deg"])))
    return {
        "roll_error_deg": _round(roll_error, 5),
        "pitch_error_deg": _round(pitch_error, 5),
        "yaw_error_deg": _round(yaw_error, 5),
        "yaw_error_rule": "wrap_deg(estimate_yaw - truth_yaw), shortest arc",
    }


def _round(value: float, digits: int = 6) -> float:
    return float(round(float(value), digits))


def unwrap_sequence(values: list[float | None]) -> list[float | None]:
    """Continuously unwrap a possibly sparse sequence of wrapped degrees."""

    result: list[float | None] = []
    previous_raw: float | None = None
    previous_unwrapped: float | None = None
    for value in values:
        if value is None:
            result.append(None)
            continue
        if previous_raw is None or previous_unwrapped is None:
            unwrapped = float(value)
        else:
            delta = float(wrap_deg(float(value) - previous_raw))
            unwrapped = previous_unwrapped + delta
        previous_raw = float(value)
        previous_unwrapped = float(unwrapped)
        result.append(float(unwrapped))
    return result
