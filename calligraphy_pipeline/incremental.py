from __future__ import annotations

from typing import Any

import numpy as np

from .image_ops import dilate_mask


def correct_stroke_mask(
    stroke_masks: np.ndarray,
    stroke_row: int,
    correction: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    corrected = np.array(stroke_masks, dtype=np.uint8, copy=True)
    height, width = corrected.shape[1:]
    operation = str(correction.get("operation", "add_rect"))
    center_x, center_y = [int(round(float(v))) for v in correction.get("center_xy", [0, 0])]
    half_width = int(correction.get("half_width", 6))
    half_height = int(correction.get("half_height", half_width))

    x0 = max(0, center_x - half_width)
    x1 = min(width, center_x + half_width + 1)
    y0 = max(0, center_y - half_height)
    y1 = min(height, center_y + half_height + 1)
    rectangle = np.zeros((height, width), dtype=bool)
    rectangle[y0:y1, x0:x1] = True

    old_mask = corrected[stroke_row].astype(bool)
    if operation == "add_rect":
        corrected[stroke_row][rectangle] = 1
    elif operation == "remove_rect":
        corrected[stroke_row][rectangle] = 0
    else:
        raise ValueError(f"unsupported mask correction operation: {operation}")

    new_mask = corrected[stroke_row].astype(bool)
    changed = old_mask != new_mask
    changed_coords = np.argwhere(changed)
    first_changed = None
    if len(changed_coords):
        row, col = (int(v) for v in changed_coords[0])
        first_changed = {"row": row, "col": col, "x": col, "y": row}

    info = {
        "stroke_row": int(stroke_row),
        "operation": operation,
        "center_xy": [center_x, center_y],
        "half_width": half_width,
        "half_height": half_height,
        "rectangle_xyxy": [x0, y0, x1 - 1, y1 - 1],
        "rectangle_pixels": int(rectangle.sum()),
        "changed_pixels": int(changed.sum()),
        "added_pixels": int(np.logical_and(~old_mask, new_mask).sum()),
        "removed_pixels": int(np.logical_and(old_mask, ~new_mask).sum()),
        "first_changed": first_changed,
    }
    return corrected, info


def affected_domain_for_stroke(
    old_mask: np.ndarray,
    new_mask: np.ndarray,
    radius: int,
) -> np.ndarray:
    union = old_mask.astype(bool) | new_mask.astype(bool)
    return dilate_mask(union, int(radius))


def compare_arrays(
    local_arrays: dict[str, np.ndarray],
    full_arrays: dict[str, np.ndarray],
    tolerance_levels: int,
) -> dict[str, Any]:
    comparison: dict[str, Any] = {}
    all_consistent = True
    for name, local in local_arrays.items():
        full = full_arrays[name]
        local_array = np.asarray(local)
        full_array = np.asarray(full)
        if local_array.shape != full_array.shape:
            comparison[name] = {
                "shape_mismatch": [list(local_array.shape), list(full_array.shape)],
                "consistent": False,
            }
            all_consistent = False
            continue
        if np.issubdtype(local_array.dtype, np.floating) or np.issubdtype(full_array.dtype, np.floating):
            diff = np.abs(local_array.astype(np.float64) - full_array.astype(np.float64))
            max_diff = float(diff.max()) if diff.size else 0.0
            exceed = diff > float(tolerance_levels)
        else:
            diff = np.abs(local_array.astype(np.int64) - full_array.astype(np.int64))
            max_diff = int(diff.max()) if diff.size else 0
            exceed = diff > int(tolerance_levels)

        diff_coords = np.argwhere(diff != 0)
        exceed_coords = np.argwhere(exceed)
        first_diff = None
        first_exceed = None
        if len(diff_coords):
            coords = [int(v) for v in diff_coords[0]]
            first_diff = {"coordinate": coords, "diff": float(diff[tuple(diff_coords[0])])}
        if len(exceed_coords):
            coords = [int(v) for v in exceed_coords[0]]
            first_exceed = {
                "coordinate": coords,
                "local_value": float(local_array[tuple(exceed_coords[0])]),
                "full_value": float(full_array[tuple(exceed_coords[0])]),
                "diff": float(diff[tuple(exceed_coords[0])]),
            }
            all_consistent = False
        comparison[name] = {
            "pixels_compared": int(diff.size),
            "max_abs_diff": max_diff,
            "tolerance_levels": int(tolerance_levels),
            "different_pixels": int(len(diff_coords)),
            "exceed_tolerance_pixels": int(len(exceed_coords)),
            "first_diff": first_diff,
            "first_exceed": first_exceed,
            "consistent": first_exceed is None,
        }
    return {"arrays": comparison, "consistent": all_consistent}


def check_region_unchanged(
    before: np.ndarray,
    after: np.ndarray,
    region: np.ndarray,
) -> dict[str, Any]:
    before_array = np.asarray(before)
    after_array = np.asarray(after)
    if before_array.shape != after_array.shape:
        return {"consistent": False, "reason": "shape_mismatch"}
    region_array = np.asarray(region, dtype=bool)
    if before_array.ndim == 3 and region_array.ndim == 2:
        region_broadcast = np.broadcast_to(region_array, before_array.shape)
    else:
        region_broadcast = region_array
    outside = ~region_broadcast
    if np.issubdtype(before_array.dtype, np.floating):
        changed = np.abs(before_array - after_array) > 1e-12
    else:
        changed = before_array != after_array
    outside_changed = changed & outside
    coords = np.argwhere(outside_changed)
    first_change = None
    if len(coords):
        first = tuple(int(v) for v in coords[0])
        first_change = {"coordinate": list(first), "before": before_array[first], "after": after_array[first]}
    return {
        "outside_pixels_checked": int(outside.sum()),
        "outside_changed_pixels": int(len(coords)),
        "first_change": first_change,
        "consistent": len(coords) == 0,
    }
