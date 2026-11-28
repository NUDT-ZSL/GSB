"""Trajectory smoothing, stabilization, border policy, and key-area checks."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import FrameConfig
from .features import affine_shift_apply
from .imaging import crop_array, resize_bilinear, unsharp_mask


def smooth_position(
    positions: list[dict[str, float]],
    window: int,
) -> tuple[float, float]:
    if not positions:
        return 0.0, 0.0
    tail = positions[-max(1, int(window)) :]
    return (
        float(np.mean([point["x"] for point in tail])),
        float(np.mean([point["y"] for point in tail])),
    )


def _valid_rect(tx: float, ty: float, width: int, height: int) -> list[int] | None:
    x0 = int(np.ceil(tx))
    y0 = int(np.ceil(ty))
    x1 = int(np.floor(width - 1 + tx)) + 1
    y1 = int(np.floor(height - 1 + ty)) + 1
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(width, x1), min(height, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def _fill_from_edges(image: np.ndarray, valid: list[int]) -> np.ndarray:
    result = np.asarray(image, dtype=np.float64).copy()
    x0, y0, x1, y1 = valid
    if x0 > 0:
        result[:, :x0] = result[:, x0 : x0 + 1]
    if x1 < result.shape[1]:
        result[:, x1:] = result[:, x1 - 1 : x1]
    if y0 > 0:
        result[:y0, :] = result[y0 : y0 + 1, :]
    if y1 < result.shape[0]:
        result[y1:, :] = result[y1 - 1 : y1, :]
    return result


def _project_rect(
    rect: list[float],
    shift_x: float,
    shift_y: float,
    crop: list[int],
    source_size: tuple[int, int],
    target_size: tuple[int, int],
) -> list[float]:
    source_width, source_height = source_size
    target_width, target_height = target_size
    x0, y0, x1, y1 = rect
    x0, x1 = x0 + shift_x, x1 + shift_x
    y0, y1 = y0 + shift_y, y1 + shift_y
    crop_width = max(1, crop[2] - crop[0])
    crop_height = max(1, crop[3] - crop[1])
    scale_x = target_width / crop_width
    scale_y = target_height / crop_height
    return [
        float((x0 - crop[0]) * scale_x),
        float((y0 - crop[1]) * scale_y),
        float((x1 - crop[0]) * scale_x),
        float((y1 - crop[1]) * scale_y),
    ]


def _critical_checks(
    truth: dict[str, Any],
    scene: dict[str, Any],
    shift_x: float,
    shift_y: float,
    valid: list[int],
    crop: list[int],
    source_size: tuple[int, int],
    target_size: tuple[int, int],
) -> tuple[list[dict[str, Any]], float, bool]:
    pose = truth["pose"]
    results: list[dict[str, Any]] = []
    minimum_coverage = 1.0
    all_visible = True
    for region in scene["critical_regions"]:
        world = region["rect"]
        source_rect = [
            float(world[0] - pose["x"]),
            float(world[1] - pose["y"]),
            float(world[2] - pose["x"]),
            float(world[3] - pose["y"]),
        ]
        shifted = [
            source_rect[0] + shift_x,
            source_rect[1] + shift_y,
            source_rect[2] + shift_x,
            source_rect[3] + shift_y,
        ]
        ix0 = max(shifted[0], valid[0])
        iy0 = max(shifted[1], valid[1])
        ix1 = min(shifted[2], valid[2])
        iy1 = min(shifted[3], valid[3])
        intersection = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
        area = max(1e-9, (shifted[2] - shifted[0]) * (shifted[3] - shifted[1]))
        coverage = float(np.clip(intersection / area, 0.0, 1.0))
        inside_crop = (
            shifted[0] >= crop[0]
            and shifted[1] >= crop[1]
            and shifted[2] <= crop[2]
            and shifted[3] <= crop[3]
        )
        final_rect = _project_rect(
            source_rect,
            shift_x,
            shift_y,
            crop,
            source_size,
            target_size,
        )
        inside_target = (
            final_rect[0] >= -0.01
            and final_rect[1] >= -0.01
            and final_rect[2] <= target_size[0] + 0.01
            and final_rect[3] <= target_size[1] + 0.01
        )
        visible = coverage >= 0.999999 and inside_crop and inside_target
        minimum_coverage = min(minimum_coverage, coverage)
        all_visible = all_visible and visible
        results.append(
            {
                "name": region["name"],
                "source_rect": source_rect,
                "final_rect": final_rect,
                "valid_coverage_ratio": coverage,
                "inside_crop": bool(inside_crop),
                "inside_target": bool(inside_target),
                "visible": bool(visible),
            }
        )
    return results, float(minimum_coverage), bool(all_visible)


def stabilize_frame(
    corrected: np.ndarray,
    path_position: dict[str, float],
    path_history: list[dict[str, float]],
    config: FrameConfig,
    truth: dict[str, Any],
    scene: dict[str, Any],
) -> dict[str, Any]:
    """Smooth and deliver one corrected frame, including a window fallback."""

    requested_window = config.smoothing_window
    candidate_windows = [requested_window]
    value = requested_window
    while value > 3:
        value = max(3, value // 2)
        if value not in candidate_windows:
            candidate_windows.append(value)
    if 3 not in candidate_windows:
        candidate_windows.append(3)

    attempts: list[dict[str, Any]] = []
    selected: dict[str, Any] | None = None
    for window in candidate_windows:
        smooth_x, smooth_y = smooth_position(path_history, window)
        shift_x = float(path_position["x"] - smooth_x)
        shift_y = float(path_position["y"] - smooth_y)
        height, width = corrected.shape[:2]
        stabilized = affine_shift_apply(corrected, shift_x, shift_y, fill=0.0)
        valid = _valid_rect(shift_x, shift_y, width, height)
        if valid is None:
            ratio = 0.0
        else:
            ratio = (valid[2] - valid[0]) * (valid[3] - valid[1]) / (width * height)
        attempt = {
            "window": int(window),
            "shift_x": shift_x,
            "shift_y": shift_y,
            "stabilized": stabilized,
            "valid_rect": valid,
            "valid_area_ratio": float(ratio),
        }
        attempts.append(attempt)
        if selected is None or ratio > selected["valid_area_ratio"] + 1e-9:
            selected = attempt
        if ratio >= config.min_crop_ratio:
            selected = attempt
            break

    assert selected is not None
    selected_window = int(selected["window"])
    fallback_reason = None
    if selected_window < requested_window:
        fallback_reason = (
            "effective_area_shrink: smoothing window reduced because transformed "
            "valid area fell below min_crop_ratio"
        )

    stabilized = selected["stabilized"]
    valid = selected["valid_rect"] or [0, 0, corrected.shape[1], corrected.shape[0]]
    height, width = corrected.shape[:2]
    black_ratio = 1.0 - (
        (valid[2] - valid[0]) * (valid[3] - valid[1]) / (width * height)
    )
    crop_ratio = 1.0 - black_ratio
    tiny_live_border = black_ratio <= 0.03
    if tiny_live_border:
        # Replicating a very thin edge is visually safer than resampling the
        # whole frame merely to remove a few border pixels.
        strategy = "fill"
        crop = [0, 0, width, height]
        delivered_source = _fill_from_edges(stabilized, valid)
    elif crop_ratio >= config.min_crop_ratio:
        strategy = "crop"
        crop = valid
        delivered_source = crop_array(stabilized, *crop)
    else:
        strategy = "fill"
        crop = [0, 0, width, height]
        delivered_source = _fill_from_edges(stabilized, valid)
    if strategy == "fill" and black_ratio > config.max_fill_ratio:
        fill_warning = "fill_ratio_exceeds_limit"
        fill_acceptable = False
    else:
        fill_warning = None
        fill_acceptable = True

    final = resize_bilinear(
        delivered_source, config.target_width, config.target_height
    )
    final = unsharp_mask(final, amount=0.68)
    critical_regions, min_coverage, critical_visible = _critical_checks(
        truth,
        scene,
        selected["shift_x"],
        selected["shift_y"],
        valid,
        crop,
        (width, height),
        (config.target_width, config.target_height),
    )
    border = {
        "left": int(max(0, valid[0])),
        "top": int(max(0, valid[1])),
        "right": int(max(0, width - valid[2])),
        "bottom": int(max(0, height - valid[3])),
    }
    return {
        "final_image": final,
        "stabilized_image": stabilized,
        "transform": {
            "tx": float(selected["shift_x"]),
            "ty": float(selected["shift_y"]),
            "matrix": [
                [1.0, 0.0, float(selected["shift_x"])],
                [0.0, 1.0, float(selected["shift_y"])],
            ],
            "path": {
                "x": float(path_position["x"]),
                "y": float(path_position["y"]),
            },
            "smoothed_path": {
                "x": float(path_position["x"] - selected["shift_x"]),
                "y": float(path_position["y"] - selected["shift_y"]),
            },
            "requested_window": int(requested_window),
            "applied_window": selected_window,
            "window_fallback": bool(selected_window < requested_window),
            "window_fallback_reason": fallback_reason,
            "window_attempts": [
                {
                    "window": item["window"],
                    "valid_area_ratio": item["valid_area_ratio"],
                }
                for item in attempts
            ],
        },
        "delivery": {
            "strategy": strategy,
            "source_size": [int(width), int(height)],
            "target_resolution": [config.target_width, config.target_height],
            "black_border_ratio": float(black_ratio),
            "black_border_pixels": border,
            "valid_rect": [int(v) for v in valid],
            "crop_rect": [int(v) for v in crop],
            "crop_resize_ratio": [float(crop_ratio)],
            "fill_warning": fill_warning,
            "fill_acceptable": bool(fill_acceptable),
            "critical_regions": critical_regions,
            "critical_min_coverage_ratio": float(min_coverage),
            "critical_visible": bool(critical_visible),
            "deliverable": bool(critical_visible and fill_acceptable),
        },
    }
