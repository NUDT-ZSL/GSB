"""Per-frame line/fiducial registration and tracking state."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .detection import detect_fiducial_candidates, detect_reference_line, match_fiducials


def _bounded_roi(shape: tuple[int, int], roi: list[int] | None = None) -> tuple[int, int, int, int]:
    height, width = shape
    if roi is None:
        # Central buoy watch region.  It intentionally excludes most of the
        # horizon and the image border, yet still covers the pitch-induced
        # vertical body excursion used by the generator.
        x0, y0, x1, y1 = int(width * 0.30), int(height * 0.22), int(width * 0.70), int(height * 0.88)
    else:
        x0, y0, x1, y1 = (int(v) for v in roi)
    x0 = max(0, min(width - 1, x0))
    y0 = max(0, min(height - 1, y0))
    x1 = max(x0 + 1, min(width, x1))
    y1 = max(y0 + 1, min(height, y1))
    return x0, y0, x1, y1


def _visibility_score(image: np.ndarray, valid_mask: np.ndarray) -> dict[str, float]:
    values = image[valid_mask > 0]
    if values.size == 0:
        return {"contrast": 0.0, "visibility": 0.0}
    p05, p50, p95 = np.percentile(values, [5, 50, 95])
    contrast = float(p95 - p05)
    # Normal conditions in the generator have contrast around 130-190; dense
    # rain/fog reduces it substantially.
    visibility = float(np.clip((contrast - 45.0) / 95.0, 0.0, 1.0))
    return {
        "contrast_p95_minus_p05": float(contrast),
        "median": float(p50),
        "visibility": visibility,
    }


def track_frame(
    corrected_image: np.ndarray,
    glare_mask_corrected: np.ndarray,
    valid_mask: np.ndarray,
    *,
    calibration: dict[str, Any],
    feature_layout: list[dict[str, Any]],
    config: dict[str, Any],
    frame_index: int,
) -> dict[str, Any]:
    """Track a single corrected frame.

    This function never consults a previous frame.  Every frame is either
    independently registered or explicitly marked as lost with a reason.
    """

    image = np.asarray(corrected_image, dtype=np.uint8)
    shape = image.shape
    tracker_config = config.get("tracking", config)
    min_matched_points = int(tracker_config.get("min_matched_points", 4))
    max_match_rms = float(tracker_config.get("max_match_rms_px", 2.2))
    highpass_threshold = float(tracker_config.get("highpass_threshold", 30.0))

    line = detect_reference_line(
        image,
        valid_mask,
        glare_mask_corrected,
        angle_min_deg=float(tracker_config.get("line_angle_min_deg", 60.0)),
        angle_max_deg=float(tracker_config.get("line_angle_max_deg", 120.0)),
        angle_step_deg=float(tracker_config.get("line_angle_step_deg", 0.15)),
    )
    candidates = detect_fiducial_candidates(
        image,
        valid_mask,
        glare_mask_corrected,
        highpass_threshold=highpass_threshold,
        min_fill=float(tracker_config.get("marker_min_fill", 0.32)),
        max_aspect=float(tracker_config.get("marker_max_aspect", 1.75)),
        max_candidates=int(tracker_config.get("max_candidates", 12)),
    )
    match = match_fiducials(
        candidates.get("candidates", []),
        feature_layout,
        min_matched_points=min_matched_points,
        max_match_rms_px=max_match_rms,
    )

    x0, y0, x1, y1 = _bounded_roi(shape, tracker_config.get("body_roi"))
    roi_mask = glare_mask_corrected[y0:y1, x0:x1]
    body_glare_coverage = float(np.mean(roi_mask > 0)) if roi_mask.size else 0.0
    visibility = _visibility_score(image, valid_mask)
    fog_visibility = float(visibility["visibility"])
    mask_fraction_frame = float(np.mean(glare_mask_corrected > 0)) if glare_mask_corrected.size else 0.0

    tracked = bool(line.get("ok")) and bool(match.get("ok"))
    confidence = 0.0
    if tracked:
        matched = match.get("matched", [])
        matched_fraction = len(matched) / max(1.0, float(len(feature_layout)))
        residual_score = math.exp(-float(match.get("rms_residual_px", 0.0)) / 1.8)
        contrast = float(np.mean([item.get("peak_contrast", 0.0) for item in matched])) if matched else 0.0
        contrast_score = float(np.clip(contrast / 105.0, 0.0, 1.0))
        mask_penalty = float(np.clip(body_glare_coverage * 1.25, 0.0, 0.5))
        confidence = float(
            np.clip(
                0.32 * matched_fraction
                + 0.30 * residual_score
                + 0.20 * contrast_score
                + 0.18 * fog_visibility
                - mask_penalty,
                0.0,
                1.0,
            )
        )

    if tracked:
        status = "tracked"
        reason_code = None
        reason = "独立配准成功；未使用任何历史帧坐标"
    else:
        status = "lost"
        if not line.get("ok"):
            reason_code = "E_TRACK_LINE"
            reason = f"水平参考线不可用：{line.get('reason', 'unknown')}"
        elif body_glare_coverage >= float(tracker_config.get("glare_loss_threshold", 0.18)):
            reason_code = "E_TRACK_GLARE"
            reason = (
                f"浮标区域反光覆盖 {body_glare_coverage:.3f}，"
                f"特征候选 {len(candidates.get('candidates', []))} 个，配准失败"
            )
        elif fog_visibility < float(tracker_config.get("fog_loss_threshold", 0.38)):
            reason_code = "E_TRACK_FOG"
            reason = f"雨雾导致图像可见度 {fog_visibility:.3f} 低于阈值，配准失败"
        else:
            reason_code = "E_TRACK_INSUFFICIENT"
            reason = match.get("reason", "匹配点不足或布局残差超限")

    marker_mask_coverage = []
    predicted_marker_mask_coverage = []
    if match.get("ok"):
        theta = math.radians(float(match["theta_deg"]))
        rotation = np.array(
            [[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]],
            dtype=np.float64,
        )
        body_center = np.asarray(match["body_center"], dtype=np.float64)
        for layout_item in feature_layout:
            expected = (
                np.asarray([layout_item["dx"], layout_item["dy"]], dtype=np.float64) @ rotation.T
                + body_center
            )
            xi = int(np.clip(round(float(expected[0])), 0, shape[1] - 1))
            yi = int(np.clip(round(float(expected[1])), 0, shape[0] - 1))
            radius = max(3, int(round(float(layout_item.get("radius", 4.0)) + 1.5)))
            patch = glare_mask_corrected[
                max(0, yi - radius) : min(shape[0], yi + radius + 1),
                max(0, xi - radius) : min(shape[1], xi + radius + 1),
            ]
            predicted_marker_mask_coverage.append(
                {
                    "id": int(layout_item["id"]),
                    "x": _round(float(expected[0]), 4),
                    "y": _round(float(expected[1]), 4),
                    "mask_fraction": _round(float(np.mean(patch > 0)) if patch.size else 0.0),
                    "matched": int(layout_item["id"]) in match.get("matched_ids", []),
                }
            )
        for item in match.get("matched", []):
            xi = int(np.clip(round(item["x"]), 0, shape[1] - 1))
            yi = int(np.clip(round(item["y"]), 0, shape[0] - 1))
            radius = max(2, int(round(float(item.get("bbox_width", 4)) / 2.0)))
            y_slice = slice(max(0, yi - radius), min(shape[0], yi + radius + 1))
            x_slice = slice(max(0, xi - radius), min(shape[1], xi + radius + 1))
            patch = glare_mask_corrected[y_slice, x_slice]
            marker_mask_coverage.append(
                {
                    "id": int(item["id"]),
                    "mask_fraction": _round(float(np.mean(patch > 0)) if patch.size else 0.0),
                    "x": item["x"],
                    "y": item["y"],
                }
            )

    return {
        "status": status,
        "ok": tracked,
        "reason_code": reason_code,
        "reason": reason,
        "frame_index": int(frame_index),
        "tracking_confidence": _round(confidence, 5),
        "residual_px": _round(float(match.get("rms_residual_px", 0.0)), 5) if match.get("ok") else None,
        "max_residual_px": _round(float(match.get("max_residual_px", 0.0)), 5) if match.get("ok") else None,
        "matched_count": int(match.get("matched_count", 0)),
        "min_matched_points": min_matched_points,
        "expected_feature_count": len(feature_layout),
        "features": match.get("matched", []),
        "missing_feature_ids": match.get("missing_ids", []),
        "candidates": candidates.get("candidates", []),
        "candidate_count": len(candidates.get("candidates", [])),
        "line": line,
        "match": match,
        "mask_evidence": {
            "frame_glare_fraction": _round(mask_fraction_frame),
            "body_roi_glare_fraction": _round(body_glare_coverage),
            "body_roi": [x0, y0, x1, y1],
            "marker_mask_coverage": marker_mask_coverage,
            "predicted_marker_mask_coverage": predicted_marker_mask_coverage,
        },
        "visibility": {key: _round(value) for key, value in visibility.items()},
        "fog_visibility": _round(fog_visibility),
        "previous_frame_substitution": False,
        "frame_dropped": False,
        "calibration_fx": calibration.get("fx"),
    }


def _round(value: float, digits: int = 6) -> float:
    return float(round(float(value), digits))
