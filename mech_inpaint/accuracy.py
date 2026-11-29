"""Ground-truth based inpainting precision report.

The deterministic generator supplies the undamaged image, analytic texture
orientation field and geometric edge annotation.  This module checks:

* angular deviation of the estimated orientation field inside the fill
* per-pixel edge offset of reconstructed structural edges
* boundary gradient jump against the clean reference
* pixel-level RMSE / PSNR versus the clean component image
"""

from __future__ import annotations

import numpy as np

from . import blending, structure, util

ANGLE_TOLERANCE_DEG = 25.0
EDGE_OFFSET_TOLERANCE_PX = 2.0
GRADIENT_JUMP_DELTA_TOLERANCE = 18.0
GRADIENT_JUMP_REL_TOLERANCE = 25.0


def orientation_accuracy(estimated: structure.OrientationField,
                         gt_angle: np.ndarray,
                         gt_conf: np.ndarray,
                         mask: np.ndarray) -> dict:
    valid = mask & (gt_conf >= 0.6)
    if not valid.any():
        return {
            "evaluated_pixels": 0,
            "skipped_reason": "no_directional_ground_truth",
            "angle_bias_deg_mean": None,
            "angle_bias_deg_p95": None,
            "within_tolerance": True,
        }
    diff = util.angular_diff(estimated.angle, gt_angle)
    diff_deg = np.rad2deg(diff[valid])
    return {
        "evaluated_pixels": int(valid.sum()),
        "angle_bias_deg_mean": float(np.mean(diff_deg)),
        "angle_bias_deg_median": float(np.median(diff_deg)),
        "angle_bias_deg_p95": float(np.percentile(diff_deg, 95)),
        "angle_bias_deg_max": float(np.max(diff_deg)),
        "tolerance_deg": ANGLE_TOLERANCE_DEG,
        "within_tolerance": bool(np.percentile(diff_deg, 95)
                                 <= ANGLE_TOLERANCE_DEG),
    }


def edge_accuracy(edge_offset: np.ndarray,
                  edge_continuation: np.ndarray,
                  tolerance: float = EDGE_OFFSET_TOLERANCE_PX) -> dict:
    values = edge_offset[edge_continuation]
    if values.size == 0:
        return {
            "evaluated_edge_pixels": 0,
            "within_tolerance": True,
            "note": "no structural edge reconstructed",
        }
    return {
        "evaluated_edge_pixels": int(values.size),
        "edge_offset_mean_px": float(np.mean(values)),
        "edge_offset_p95_px": float(np.percentile(values, 95)),
        "edge_offset_max_px": float(np.max(values)),
        "tolerance_px": tolerance,
        "within_tolerance": bool(np.percentile(values, 95) <= tolerance),
    }


def boundary_accuracy(restored: np.ndarray, clean: np.ndarray,
                      mask: np.ndarray) -> dict:
    restored_report = blending.analyze_boundary(restored, mask)
    clean_report = blending.analyze_boundary(clean, mask)
    delta = abs(restored_report.metrics["mean_gradient_jump"]
                - clean_report.metrics["mean_gradient_jump"])
    return {
        "restored_mean_gradient_jump":
            restored_report.metrics["mean_gradient_jump"],
        "clean_mean_gradient_jump":
            clean_report.metrics["mean_gradient_jump"],
        "gradient_jump_delta": float(delta),
        "restored_p95_gradient_jump":
            restored_report.metrics["p95_gradient_jump"],
        "clean_p95_gradient_jump":
            clean_report.metrics["p95_gradient_jump"],
        "delta_tolerance": GRADIENT_JUMP_DELTA_TOLERANCE,
        "rel_tolerance": GRADIENT_JUMP_REL_TOLERANCE,
        "p95_allowed": float(clean_report.metrics["p95_gradient_jump"]
                             + GRADIENT_JUMP_REL_TOLERANCE),
        "within_tolerance":
            bool(delta <= GRADIENT_JUMP_DELTA_TOLERANCE
                 and restored_report.metrics["p95_gradient_jump"]
                 <= clean_report.metrics["p95_gradient_jump"]
                 + GRADIENT_JUMP_REL_TOLERANCE),
    }


def pixel_accuracy(restored: np.ndarray, clean: np.ndarray,
                   mask: np.ndarray) -> dict:
    diff = restored[mask] - clean[mask]
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    psnr = float(20 * np.log10(255.0 / rmse)) if rmse > 1e-8 else 99.0
    return {"rmse": round(rmse, 4), "psnr_db": round(psnr, 4),
            "evaluated_pixels": int(mask.sum())}


def build_accuracy_report(restored, clean, mask, field, sample,
                          edge_offset, edge_continuation,
                          continuity_score) -> dict:
    orientation = orientation_accuracy(
        field, sample.orientation, sample.orient_conf, mask)
    edges = edge_accuracy(edge_offset, edge_continuation)
    boundary = boundary_accuracy(restored, clean, mask)
    pixels = pixel_accuracy(restored, clean, mask)
    checks = [
        orientation["within_tolerance"],
        edges["within_tolerance"],
        boundary["within_tolerance"],
        continuity_score >= 60.0,
    ]
    return {
        "component_id": sample.component_id,
        "tolerances": {
            "orientation_deg": ANGLE_TOLERANCE_DEG,
            "edge_offset_px": EDGE_OFFSET_TOLERANCE_PX,
            "gradient_jump_delta": GRADIENT_JUMP_DELTA_TOLERANCE,
            "gradient_jump_rel": GRADIENT_JUMP_REL_TOLERANCE,
            "continuity_score": 60.0,
        },
        "orientation": orientation,
        "edges": edges,
        "boundary": boundary,
        "pixels": pixels,
        "continuity_score": continuity_score,
        "all_passed": bool(all(checks)),
    }
