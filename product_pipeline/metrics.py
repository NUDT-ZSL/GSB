"""Quality measurements against analytic ideal frames."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import QUALITY_LIMITS
from .imaging import gray_float
from .rolling_shutter import estimate_row_slopes


def line_straightness(image: np.ndarray) -> dict[str, Any]:
    info = estimate_row_slopes(image)
    left = float(info["left_edge"]["residual_px"])
    right = float(info["right_edge"]["residual_px"])
    value = float(np.mean([left, right]))
    return {
        "value_px": value,
        "left_px": left,
        "right_px": right,
        "left_slope": float(info["left_edge"]["slope"]),
        "right_slope": float(info["right_edge"]["slope"]),
    }


def _label_roi(image: np.ndarray) -> tuple[int, int, int, int]:
    height, width = image.shape[:2]
    return (
        int(round(width * 0.34)),
        int(round(height * 0.24)),
        int(round(width * 0.91)),
        int(round(height * 0.67)),
    )


def label_sharpness(image: np.ndarray) -> dict[str, float]:
    gray = gray_float(image)
    x0, y0, x1, y1 = _label_roi(gray)
    roi = gray[y0:y1, x0:x1]
    if roi.shape[0] < 7 or roi.shape[1] < 7:
        return {"laplacian_mean_abs": 0.0, "gradient_mean": 0.0}
    laplacian = (
        4.0 * roi[1:-1, 1:-1]
        - roi[:-2, 1:-1]
        - roi[2:, 1:-1]
        - roi[1:-1, :-2]
        - roi[1:-1, 2:]
    )
    gx = roi[1:-1, 2:] - roi[1:-1, :-2]
    gy = roi[2:, 1:-1] - roi[:-2, 1:-1]
    return {
        "laplacian_mean_abs": float(np.mean(np.abs(laplacian))),
        "gradient_mean": float(np.mean(np.hypot(gx, gy))),
    }


def _truth_row_offsets(truth: dict[str, Any], height: int, fps: float) -> np.ndarray:
    pose = truth["pose"]
    readout = float(pose["row_readout_seconds"])
    u = np.arange(height, dtype=np.float64) / max(1, height - 1)
    vx = float(pose["vx_px_per_frame"])
    vy = float(pose["vy_px_per_frame"])
    dx = -vx * readout * fps * (u - 0.5)
    dy = -vy * readout * fps * (u - 0.5)
    return np.column_stack([dx, dy])


def evaluate_quality(
    final_image: np.ndarray,
    ideal_image: np.ndarray,
    truth: dict[str, Any],
    frame_record: dict[str, Any],
    limits: dict[str, float] | None = None,
    fps: float = 24.0,
) -> dict[str, Any]:
    limits = {**QUALITY_LIMITS, **(limits or {})}
    actual_line = line_straightness(final_image)
    ideal_line = line_straightness(ideal_image)
    actual_sharp = label_sharpness(final_image)
    ideal_sharp = label_sharpness(ideal_image)
    ideal_focus = max(ideal_sharp["laplacian_mean_abs"], 1e-8)
    sharpness_ratio = actual_sharp["laplacian_mean_abs"] / ideal_focus
    line_pass = actual_line["value_px"] <= float(limits["line_straightness_px"])
    sharpness_pass = sharpness_ratio >= float(limits["label_sharpness_ratio"])

    row_offsets = frame_record.get("_row_offsets_array")
    height = int(row_offsets.shape[0]) if row_offsets is not None else final_image.shape[0]
    truth_offsets = _truth_row_offsets(truth, height, fps)
    if row_offsets is not None and row_offsets.shape == truth_offsets.shape:
        # Compare shapes after removing the arbitrary global center offset.
        estimate_centered = row_offsets - row_offsets.mean(axis=0, keepdims=True)
        truth_centered = truth_offsets - truth_offsets.mean(axis=0, keepdims=True)
        row_motion_error = float(
            np.sqrt(np.mean((estimate_centered - truth_centered) ** 2))
        )
    else:
        row_motion_error = 99.0
    estimated_path = frame_record.get("trajectory", {})
    truth_relative = truth["pose_relative_to_first"]
    path_error = float(
        np.hypot(
            float(estimated_path.get("x", 0.0)) - float(truth_relative["x"]),
            float(estimated_path.get("y", 0.0)) - float(truth_relative["y"]),
        )
    )
    motion_error = float(max(row_motion_error, path_error))

    ideal_resampling_line = ideal_line["value_px"]
    resampling_error = float(max(0.0, actual_line["value_px"] - ideal_resampling_line))
    interpolation_error = float(
        max(resampling_error, abs(1.0 - sharpness_ratio) * 2.0)
    )

    failures: list[str] = []
    if not line_pass:
        failures.append("line_straightness")
    if not sharpness_pass:
        failures.append("label_sharpness")
    attribution: list[str] = []
    if failures:
        if motion_error > float(limits["line_straightness_px"]):
            attribution.append("motion_estimation_error")
        if resampling_error > float(limits["line_straightness_px"]) * 0.5:
            attribution.append("resampling_interpolation_error")
        if not attribution:
            attribution.append("resampling_interpolation_error")

    return {
        "line_straightness_px": actual_line["value_px"],
        "line_left_px": actual_line["left_px"],
        "line_right_px": actual_line["right_px"],
        "line_slope_left": actual_line["left_slope"],
        "line_slope_right": actual_line["right_slope"],
        "ideal_line_straightness_px": ideal_line["value_px"],
        "line_tolerance_px": float(limits["line_straightness_px"]),
        "line_pass": bool(line_pass),
        "label_sharpness": actual_sharp["laplacian_mean_abs"],
        "ideal_label_sharpness": ideal_sharp["laplacian_mean_abs"],
        "label_sharpness_ratio": float(sharpness_ratio),
        "sharpness_tolerance_ratio": float(limits["label_sharpness_ratio"]),
        "sharpness_pass": bool(sharpness_pass),
        "motion_estimation_error_px": motion_error,
        "row_motion_estimation_error_px": row_motion_error,
        "trajectory_estimation_error_px": path_error,
        "resampling_interpolation_error_px": interpolation_error,
        "failures": failures,
        "failure_sources": attribution,
        "passed": bool(line_pass and sharpness_pass),
    }
