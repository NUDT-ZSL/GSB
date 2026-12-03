"""Truth-mask validation and illumination edge false-positive measurements."""

from __future__ import annotations

from typing import Any

import numpy as np


def evaluate_truth(
    anomaly_mask: np.ndarray,
    truth_mask: np.ndarray,
    truth_metadata: dict[str, Any],
    edge_band_fraction: float,
) -> dict[str, Any]:
    anomaly = np.asarray(anomaly_mask, dtype=bool)
    truth = np.asarray(truth_mask)
    if anomaly.shape != truth.shape:
        raise ValueError(
            f"异常掩码尺寸 {anomaly.shape} 与真值掩码 {truth.shape} 不一致"
        )
    height, width = truth.shape
    truth_any = truth != 0
    intersection = int(np.count_nonzero(anomaly & truth_any))
    union = int(np.count_nonzero(anomaly | truth_any))
    truth_area = int(np.count_nonzero(truth_any))
    predicted_area = int(np.count_nonzero(anomaly))
    iou = float(intersection / union) if union else 1.0
    pixel_recall = float(intersection / truth_area) if truth_area else 1.0

    per_defect: list[dict[str, Any]] = []
    matched = 0
    for defect in truth_metadata.get("defects", []):
        x0, y0, x1, y1 = [int(value) for value in defect["pixel_bbox_xyxy"]]
        category = int(defect["kind_id"])
        truth_instance = np.zeros_like(truth_any)
        truth_instance[y0:y1, x0:x1] = truth[y0:y1, x0:x1] == category
        instance_area = int(np.count_nonzero(truth_instance))
        overlap = int(np.count_nonzero(anomaly & truth_instance))
        overlap_ratio = float(overlap / instance_area) if instance_area else 0.0
        predicted_near = anomaly[y0:y1, x0:x1]
        predicted_near_area = int(np.count_nonzero(predicted_near))
        instance_union = instance_area + predicted_near_area - overlap
        instance_iou = (
            float(overlap / instance_union) if instance_union else 1.0
        )
        hit = overlap_ratio >= 0.10
        matched += int(hit)
        per_defect.append(
            {
                "id": defect["id"],
                "kind": defect["kind"],
                "meter_start": defect["meter_start"],
                "meter_end": defect["meter_end"],
                "truth_area_px": instance_area,
                "overlap_px": overlap,
                "overlap_ratio": round(overlap_ratio, 6),
                "iou": round(instance_iou, 6),
                "matched": hit,
            }
        )

    defect_count = len(per_defect)
    recall = float(matched / defect_count) if defect_count else 1.0
    edge_count = max(1, int(round(float(edge_band_fraction) * width)))
    edge_band = np.zeros_like(anomaly)
    edge_band[:, :edge_count] = True
    edge_band[:, width - edge_count :] = True
    edge_false = anomaly & edge_band & ~truth_any
    edge_false_area = int(np.count_nonzero(edge_false))
    full_false_area = int(np.count_nonzero(anomaly & ~truth_any))
    image_area = height * width
    edge_band_area = int(np.count_nonzero(edge_band))
    broken_truth = [
        item for item in per_defect if item["kind"] == "broken_end"
    ]
    broken_recall = (
        float(sum(item["matched"] for item in broken_truth) / len(broken_truth))
        if broken_truth
        else 1.0
    )
    return {
        "defect_recall": round(recall, 6),
        "broken_end_recall": round(broken_recall, 6),
        "iou": round(iou, 6),
        "pixel_recall": round(pixel_recall, 6),
        "truth_area_px": truth_area,
        "predicted_area_px": predicted_area,
        "intersection_px": intersection,
        "union_px": union,
        "false_positive_area_px": full_false_area,
        "false_positive_fraction_of_image": round(full_false_area / image_area, 8),
        "edge_band": {
            "fraction_each_side": float(edge_band_fraction),
            "width_px_each_side": edge_count,
            "area_px": edge_band_area,
            "false_positive_area_px": edge_false_area,
            "false_positive_fraction_of_image": round(
                edge_false_area / image_area, 8
            ),
            "false_positive_fraction_of_edge_band": round(
                edge_false_area / max(1, edge_band_area), 8
            ),
        },
        "defect_count": defect_count,
        "matched_defect_count": matched,
        "per_defect": per_defect,
    }
