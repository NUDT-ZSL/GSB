"""Rolling-shutter model, line-slope estimation, and row-wise resampling."""

from __future__ import annotations

from typing import Any

import numpy as np

from .imaging import bilinear_sample, gray_float


def _subpixel_peak(values: np.ndarray, index: int) -> float:
    if index <= 0 or index >= len(values) - 1:
        return float(index)
    left, middle, right = float(values[index - 1]), float(values[index]), float(values[index + 1])
    denominator = left - 2.0 * middle + right
    if abs(denominator) < 1e-9:
        return float(index)
    offset = 0.5 * (left - right) / denominator
    return float(index + np.clip(offset, -0.5, 0.5))


def _fit_line_robust(
    y: np.ndarray, x: np.ndarray
) -> tuple[float, float, float, float]:
    if len(y) < 8:
        return 0.0, float(np.median(x)) if len(x) else 0.0, 0.0, 99.0
    mask = np.ones(len(y), dtype=bool)
    slope, intercept = 0.0, float(np.median(x))
    residual = np.zeros(len(x))
    for _ in range(4):
        design = np.column_stack([y[mask], np.ones(int(mask.sum()))])
        slope, intercept = np.linalg.lstsq(design, x[mask], rcond=None)[0]
        residual = x - (slope * y + intercept)
        mad = float(np.median(np.abs(residual[mask] - np.median(residual[mask]))))
        limit = max(0.35, 3.0 * 1.4826 * mad)
        new_mask = np.abs(residual) < limit
        if new_mask.sum() < max(8, int(0.55 * len(y))):
            break
        if np.array_equal(new_mask, mask):
            break
        mask = new_mask
    inlier_ratio = float(mask.mean())
    rms = float(np.sqrt(np.mean(residual[mask] ** 2))) if mask.any() else 99.0
    return (
        float(slope),
        float(intercept),
        inlier_ratio * max(0.0, 1.0 - rms / 2.0),
        rms,
    )


def _detect_edge(
    image: np.ndarray,
    x_start: int,
    x_end: int,
    y_start: int,
    y_end: int,
) -> dict[str, Any]:
    gray = gray_float(image)
    height, width = gray.shape
    x_start = max(2, int(x_start))
    x_end = min(width - 2, int(x_end))
    y_start = max(3, int(y_start))
    y_end = min(height - 3, int(y_end))
    if x_end <= x_start or y_end <= y_start:
        return {
            "slope": 0.0,
            "intercept": float((x_start + x_end) * 0.5),
            "confidence": 0.0,
            "edge_x": float((x_start + x_end) * 0.5),
            "residual_px": 99.0,
        }
    gx = np.abs(gray[:, 2:] - gray[:, :-2])
    strength = gx[y_start:y_end, x_start - 1 : x_end - 1].sum(axis=0)
    base_index = int(np.argmax(strength))
    base_x = _subpixel_peak(strength, base_index) + x_start
    rows = np.arange(y_start + 2, y_end - 2)
    values = np.empty(len(rows), dtype=np.float64)
    for i, y in enumerate(rows):
        lo = max(1, int(round(base_x)) - 8)
        hi = min(width - 1, int(round(base_x)) + 9)
        profile = gx[y - 1, lo - 1 : hi - 1]
        if len(profile) == 0:
            values[i] = base_x
            continue
        peak = int(np.argmax(profile))
        values[i] = _subpixel_peak(profile, peak) + lo
    slope, intercept, quality, residual = _fit_line_robust(
        rows.astype(np.float64), values
    )
    if abs(slope) > 0.08 or quality < 0.18:
        slope = 0.0
        intercept = float(base_x)
        quality *= 0.35
    return {
        "slope": float(slope),
        "intercept": float(intercept),
        "confidence": float(np.clip(quality, 0.0, 1.0)),
        "edge_x": float(intercept + slope * (height - 1) * 0.5),
        "residual_px": float(residual),
    }


def estimate_row_slopes(image: np.ndarray) -> dict[str, Any]:
    """Estimate horizontal/vertical shear slopes from the product outline."""

    height, width = image.shape[:2]
    y0, y1 = int(height * 0.14), int(height * 0.94)
    left = _detect_edge(image, int(width * 0.16), int(width * 0.43), y0, y1)
    right = _detect_edge(image, int(width * 0.70), int(width * 0.97), y0, y1)
    candidates = [
        (left["slope"], left["confidence"]),
        (right["slope"], right["confidence"]),
    ]
    total_weight = sum(weight for _, weight in candidates if weight > 0)
    if total_weight > 0:
        slope = sum(value * weight for value, weight in candidates) / total_weight
    else:
        slope = 0.0
    confidence = float(np.mean([left["confidence"], right["confidence"]]))
    disagreement = abs(left["slope"] - right["slope"])
    confidence *= max(0.0, 1.0 - disagreement / 0.035)
    return {
        "row_dx_slope": float(slope),
        "confidence": float(np.clip(confidence, 0.0, 1.0)),
        "left_edge": left,
        "right_edge": right,
        "left_x": left["edge_x"],
        "right_x": right["edge_x"],
    }


def estimate_horizontal_edges(image: np.ndarray) -> dict[str, Any]:
    """Locate the upper/lower product outline rows for vertical-motion tracking."""

    gray = gray_float(image)
    height, width = gray.shape
    gy = np.abs(gray[2:, :] - gray[:-2, :])
    x0, x1 = int(width * 0.30), int(width * 0.88)
    bands = (
        ("top", int(height * 0.06), int(height * 0.34)),
        ("bottom", int(height * 0.68), int(height * 0.98)),
    )
    result: dict[str, Any] = {}
    for name, y0, y1 in bands:
        y0, y1 = max(2, y0), min(height - 2, y1)
        if y1 <= y0:
            result[f"{name}_edge_y"] = None
            result[f"{name}_confidence"] = 0.0
            continue
        strength = gy[y0 - 1 : y1 - 1, x0:x1].sum(axis=1)
        base = _subpixel_peak(strength, int(np.argmax(strength))) + y0
        values: list[float] = []
        for x in range(x0, x1, 2):
            lo = max(2, int(round(base)) - 6)
            hi = min(height - 1, int(round(base)) + 7)
            profile = gy[lo - 1 : hi - 1, x]
            if len(profile) == 0:
                continue
            peak = int(np.argmax(profile))
            values.append(_subpixel_peak(profile, peak) + lo)
        if len(values) < 10:
            result[f"{name}_edge_y"] = float(base)
            result[f"{name}_confidence"] = 0.0
            continue
        values_array = np.asarray(values)
        median = float(np.median(values_array))
        mad = float(np.median(np.abs(values_array - median)))
        inliers = np.abs(values_array - median) < max(0.75, 3.0 * 1.4826 * mad)
        refined = float(np.median(values_array[inliers])) if inliers.any() else median
        result[f"{name}_edge_y"] = refined
        result[f"{name}_confidence"] = float(
            np.clip(inliers.mean() * (len(values) / max(1, (x1 - x0) / 2)), 0.0, 1.0)
        )
    return result


def estimate_readout_seconds(
    row_dx_slope: float,
    velocity_x_px_per_frame: float,
    height: int,
    fps: float,
) -> dict[str, Any]:
    """Infer exposure readout time from line shear and measured velocity."""

    denominator = velocity_x_px_per_frame * fps
    if abs(velocity_x_px_per_frame) < 0.18 or abs(denominator) < 1e-9:
        return {
            "readout_seconds": None,
            "confidence": 0.0,
            "reason": "horizontal_velocity_too_small",
        }
    estimate = -float(row_dx_slope) * max(1, height - 1) / denominator
    plausible = 0.0005 <= abs(estimate) <= 0.08
    if not plausible:
        return {
            "readout_seconds": float(estimate),
            "confidence": 0.08,
            "reason": "outside_physical_plausibility_window",
        }
    relative_velocity = min(1.0, abs(velocity_x_px_per_frame) / 1.2)
    return {
        "readout_seconds": float(estimate),
        "confidence": float(np.clip(0.45 + 0.45 * relative_velocity, 0.0, 0.95)),
        "reason": None,
    }


def build_row_offsets(
    height: int,
    row_dx_slope: float,
    row_dy_slope: float,
    max_shift: float = 6.0,
) -> np.ndarray:
    center = (height - 1) * 0.5
    row = np.arange(height, dtype=np.float64) - center
    dx = np.clip(row_dx_slope * row, -max_shift, max_shift)
    dy = np.clip(row_dy_slope * row, -max_shift, max_shift)
    return np.column_stack([dx, dy])


def correct_rolling_shutter(
    image: np.ndarray,
    row_offsets: np.ndarray,
    fill: float = 0.0,
) -> np.ndarray:
    """Apply the inverse row-varying sampling warp."""

    original = np.asarray(image)
    if original.dtype == np.uint8:
        gray = original.astype(np.float64) / 255.0
    else:
        gray = original.astype(np.float64)
    height, width = gray.shape[:2]
    offsets = np.asarray(row_offsets, dtype=np.float64)
    if offsets.shape != (height, 2):
        raise ValueError(f"row offsets must have shape ({height}, 2)")
    yy, xx = np.indices((height, width), dtype=np.float64)
    xs = xx + offsets[:, 0][:, None]
    ys = yy + offsets[:, 1][:, None]
    corrected = bilinear_sample(gray, xs, ys, fill=fill)
    return corrected


def estimate_and_correct(
    image: np.ndarray,
    motion_x_px_per_frame: float,
    motion_y_px_per_frame: float,
    fps: float,
    edge_info: dict[str, Any] | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    height = image.shape[0]
    if edge_info is None:
        edge_info = estimate_row_slopes(image)
        edge_info = {**edge_info, **estimate_horizontal_edges(image)}
    readout = estimate_readout_seconds(
        edge_info["row_dx_slope"], motion_x_px_per_frame, height, fps
    )
    if readout["readout_seconds"] is None:
        # Keep the shape correction even when readout cannot be normalized by
        # a nearly stationary horizontal velocity.
        effective_readout = 0.0
    else:
        effective_readout = readout["readout_seconds"]
    row_dy_slope = (
        -motion_y_px_per_frame * fps * effective_readout / max(1, height - 1)
    )
    row_offsets = build_row_offsets(
        height, edge_info["row_dx_slope"], row_dy_slope
    )
    corrected = correct_rolling_shutter(image, row_offsets)
    info = {
        **edge_info,
        "readout_seconds": readout["readout_seconds"],
        "readout_confidence": readout["confidence"],
        "readout_reason": readout["reason"],
        "row_dy_slope": float(row_dy_slope),
        "row_offsets": [
            {"y": int(y), "dx": float(row_offsets[y, 0]), "dy": float(row_offsets[y, 1])}
            for y in range(height)
        ],
        "max_abs_dx": float(np.max(np.abs(row_offsets[:, 0]))),
        "max_abs_dy": float(np.max(np.abs(row_offsets[:, 1]))),
    }
    return corrected, info
