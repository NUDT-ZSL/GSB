from __future__ import annotations

from typing import Any

import numpy as np

from .array_ops import local_variance
from .config import PipelineConfig
from .sample import Sample


def mask_metrics(predicted: np.ndarray, truth: np.ndarray) -> dict[str, float | int]:
    prediction = np.asarray(predicted, dtype=bool)
    reference = np.asarray(truth, dtype=bool)
    tp = int(np.count_nonzero(prediction & reference))
    fp = int(np.count_nonzero(prediction & ~reference))
    fn = int(np.count_nonzero(~prediction & reference))
    tn = int(np.count_nonzero(~prediction & ~reference))
    recall = tp / (tp + fn) if tp + fn else 1.0
    precision = tp / (tp + fp) if tp + fp else 1.0
    false_discovery_rate = fp / (tp + fp) if tp + fp else 0.0
    false_positive_rate = fp / (fp + tn) if fp + tn else 0.0
    specificity = tn / (tn + fp) if tn + fp else 1.0
    iou = tp / (tp + fp + fn) if tp + fp + fn else 1.0
    f1 = 2.0 * tp / (2.0 * tp + fp + fn) if 2.0 * tp + fp + fn else 1.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "recall": float(recall),
        "precision": float(precision),
        "false_discovery_rate": float(false_discovery_rate),
        "false_positive_rate": float(false_positive_rate),
        "specificity": float(specificity),
        "iou": float(iou),
        "f1": float(f1),
    }


def _issue_codes(
    brightness_exceeded: bool,
    variance_exceeded: bool,
    damage_check_qualified: bool,
) -> list[str]:
    issues: list[str] = []
    if brightness_exceeded:
        issues.append("illumination_correction_insufficient")
    if variance_exceeded:
        issues.append("texture_fusion_mismatch")
    if not damage_check_qualified:
        issues.append("damage_verification_mismatch")
    return issues


def _issue_labels(issues: list[str]) -> list[str]:
    labels = {
        "illumination_correction_insufficient": "亮度校正不足",
        "texture_fusion_mismatch": "纹理融合失配",
        "damage_verification_mismatch": "损伤核对不通过",
    }
    return [labels[issue] for issue in issues]


def seam_quality_metrics(
    fused: np.ndarray,
    predicted_mask: np.ndarray,
    truth_mask: np.ndarray,
    sample: Sample,
    config: PipelineConfig,
) -> list[dict[str, Any]]:
    variance_map = local_variance(fused, max(3, int(config.variance_window)))
    band = max(3, int(config.metric_band_width))
    local_half = band + 6
    rows: list[dict[str, Any]] = []
    for seam in sample.seams:
        x = int(seam["x"])
        left_start = max(0, x - band)
        right_end = min(sample.width, x + band)
        left = np.asarray(fused[:, left_start:x], dtype=np.float64)
        right = np.asarray(fused[:, x:right_end], dtype=np.float64)
        left_median = float(np.median(left))
        right_median = float(np.median(right))
        brightness_signed_diff = right_median - left_median
        brightness_diff = abs(brightness_signed_diff)

        left_variance = float(np.median(variance_map[:, left_start:x]))
        right_variance = float(np.median(variance_map[:, x:right_end]))
        variance_signed_diff = right_variance - left_variance
        variance_diff = abs(variance_signed_diff)
        brightness_exceeded = brightness_diff > float(config.brightness_tolerance)
        variance_exceeded = variance_diff > float(config.variance_tolerance)

        local_x0 = max(0, x - local_half)
        local_x1 = min(sample.width, x + local_half)
        local_pred = predicted_mask[:, local_x0:local_x1]
        local_truth = truth_mask[:, local_x0:local_x1]
        local_metrics = mask_metrics(local_pred, local_truth)
        local_truth_pixels = int(local_truth.sum())
        local_predicted_pixels = int(local_pred.sum())
        if local_truth_pixels > 0:
            damage_check_qualified = bool(
                local_metrics["recall"] >= float(config.min_seam_damage_recall)
                and local_metrics["false_discovery_rate"]
                <= float(config.max_seam_false_discovery_rate)
            )
        else:
            damage_check_qualified = bool(
                local_metrics["fp"] <= int(config.max_seam_false_pixels)
            )
        issues = _issue_codes(brightness_exceeded, variance_exceeded, damage_check_qualified)
        status = "qualified" if not issues else "unqualified"
        labels = _issue_labels(issues)
        row: dict[str, Any] = {
            "seam_id": int(seam["seam_id"]),
            "position_x": x,
            "left_block_id": int(seam["left_block_id"]),
            "right_block_id": int(seam["right_block_id"]),
            "left_segment": seam["left_segment"],
            "right_segment": seam["right_segment"],
            "segment_id": seam["segment_id"],
            "brightness_diff": brightness_diff,
            "brightness_signed_diff": brightness_signed_diff,
            "brightness_tolerance": float(config.brightness_tolerance),
            "brightness_exceeded": brightness_exceeded,
            "variance_diff": variance_diff,
            "variance_signed_diff": variance_signed_diff,
            "variance_tolerance": float(config.variance_tolerance),
            "variance_exceeded": variance_exceeded,
            "local_x0": local_x0,
            "local_x1": local_x1,
            "local_truth_pixels": local_truth_pixels,
            "local_predicted_pixels": local_predicted_pixels,
            "local_tp": int(local_metrics["tp"]),
            "local_fp": int(local_metrics["fp"]),
            "local_fn": int(local_metrics["fn"]),
            "local_recall": float(local_metrics["recall"]),
            "local_precision": float(local_metrics["precision"]),
            "local_false_discovery_rate": float(local_metrics["false_discovery_rate"]),
            "local_iou": float(local_metrics["iou"]),
            "damage_check_qualified": damage_check_qualified,
            "issue_codes": "|".join(issues),
            "issue_type": "|".join(issues) if issues else "none",
            "issue_label": "|".join(labels) if labels else "无",
            "conclusion": status,
            "conclusion_label": "合格" if status == "qualified" else "不合格",
        }
        rows.append(row)
    return rows
