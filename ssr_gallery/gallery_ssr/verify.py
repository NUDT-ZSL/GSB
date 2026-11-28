"""Consistency and ground-truth verification."""

from __future__ import annotations

import numpy as np

from .geometry import project_point

COMPARE_KEYS = (
    "color",
    "intensity",
    "visibility",
    "path_length",
    "first_path_length",
)


def compare_results(incremental, full):
    """Per-pixel comparison of two result dicts."""
    report = {}
    all_diff = None
    max_dev = 0.0
    for key in COMPARE_KEYS:
        a = np.asarray(incremental[key], dtype=np.float64)
        b = np.asarray(full[key], dtype=np.float64)
        if a.ndim == 3:
            diff = np.max(np.abs(a - b), axis=-1)
        else:
            diff = np.abs(a - b)
        diff_mask = diff > 0.0
        max_dev = max(max_dev, float(np.max(diff)) if diff.size else 0.0)
        all_diff = diff_mask if all_diff is None else (all_diff | diff_mask)
    ys, xs = np.nonzero(all_diff)
    report["diff_pixel_count"] = int(len(xs))
    report["max_channel_deviation"] = round(max_dev, 12)
    report["diff_pixels"] = [[int(x), int(y)] for x, y in zip(xs, ys)]
    return report, all_diff


def check_truth_pixels(scene, truth, outputs):
    """Compare first-hit points and path lengths against ground truth."""
    width = scene["resolution"]["width"]
    height = scene["resolution"]["height"]
    camera = scene["camera"]
    tol = truth["tolerances"]
    fov = float(camera["fov_y_deg"]) * np.pi / 180.0
    fy = height / (2.0 * np.tan(fov * 0.5))
    checks = []
    for entry in truth["pixels"]:
        px, py = entry["pixel"]
        hit_point = outputs["first_hit_point"][py, px]
        path_length = float(outputs["first_path_length"][py, px])
        expected_point = np.asarray(entry["hit_point"], dtype=np.float64)
        hit_depth = float(entry.get("hit_depth", 0.0))
        if np.any(np.isnan(hit_point)):
            point_err = float("inf")
            screen_err = float("inf")
        else:
            point_err = float(np.linalg.norm(hit_point - expected_point))
            proj = project_point(camera, hit_point, width, height)
            if proj is None:
                screen_err = float("inf")
            else:
                screen_err = float(
                    max(
                        abs(proj[0] - entry["screen"][0]),
                        abs(proj[1] - entry["screen"][1]),
                    )
                )
        length_err = abs(path_length - float(entry["path_length"]))
        # A world-space hit-point error of delta at depth z projects to
        # delta * fy / z screen pixels; the screen tolerance scales
        # accordingly.
        screen_tol = tol["screen"]
        if hit_depth > 0.0:
            screen_tol = tol["screen"] + tol["hit_point"] * fy / hit_depth
        ok = (
            point_err <= tol["hit_point"]
            and length_err <= tol["path_length"]
            and screen_err <= screen_tol
        )
        checks.append(
            {
                "pixel": [int(px), int(py)],
                "surface": entry["surface"],
                "hit_point_error": round(point_err, 6),
                "path_length_error": round(length_err, 6),
                "screen_error": round(screen_err, 6),
                "screen_tolerance": round(screen_tol, 6),
                "within_tolerance": bool(ok),
            }
        )
    return checks


def check_occlusion(truth, visibility):
    """Verify visibility labels on truth-annotated occluded pixels."""
    mismatches = []
    for px, py in truth["occluded_pixels"]:
        if int(visibility[py, px]) != 2:
            mismatches.append([int(px), int(py)])
    return mismatches
