from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .constants import (
    CLASSES,
    DEFAULT_CONFIDENCE_THRESHOLD,
    DEFAULT_LOCATION_IOU_THRESHOLD,
    DEFAULT_MAX_SHIFT_PX,
    DEFAULT_MIN_IOU_GAIN,
    SCHEMA_VERSION,
)
from .util import BusinessError, fingerprint, read_json, write_json

TRIGGER_LABELS = {
    "low_calibrated_confidence": "校准置信度低于阈值",
    "insufficient_iou_improvement": "位置修正后交并比仍低且改善不足",
    "large_box_displacement": "修正框位移超过阈值",
}


def build_review_queue(
    located_path: str | Path,
    manifest_path: str | Path,
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
    location_iou_threshold: float = DEFAULT_LOCATION_IOU_THRESHOLD,
    min_iou_gain: float = DEFAULT_MIN_IOU_GAIN,
    max_shift_px: float = DEFAULT_MAX_SHIFT_PX,
) -> dict[str, Any]:
    located = read_json(located_path, "位置修正结果")
    manifest = read_json(manifest_path, "合成数据 manifest")
    if not 0.0 <= confidence_threshold <= 1.0:
        raise BusinessError("复核置信度阈值必须位于 [0, 1]")
    if not 0.0 <= location_iou_threshold <= 1.0:
        raise BusinessError("位置交并比阈值必须位于 [0, 1]")
    if min_iou_gain < 0.0 or max_shift_px < 0.0:
        raise BusinessError("IoU 改善与位移阈值必须为非负数")

    segment_by_image = {
        record["image_id"]: {
            "voyage": record.get("voyage"),
            "segment": record.get("segment"),
        }
        for record in manifest.get("images", [])
    }
    items: list[dict[str, Any]] = []
    for candidate in located.get("candidates", []):
        calibrated_confidence = float(candidate["calibrated_confidence"])
        iou_before = float(candidate["iou_before"])
        iou_after = float(candidate["iou_after"])
        iou_gain = iou_after - iou_before
        shift_px = float(candidate["shift_px"])
        trigger_codes: list[str] = []
        if calibrated_confidence < confidence_threshold:
            trigger_codes.append("low_calibrated_confidence")
        if iou_after < location_iou_threshold and iou_gain < min_iou_gain:
            trigger_codes.append("insufficient_iou_improvement")
        if shift_px > max_shift_px:
            trigger_codes.append("large_box_displacement")
        if not trigger_codes:
            continue
        image_meta = segment_by_image.get(candidate["image_id"], {})
        item = {
            "candidate_id": candidate["candidate_id"],
            "image_id": candidate["image_id"],
            "voyage": image_meta.get("voyage"),
            "segment": image_meta.get("segment"),
            "class": candidate["class"],
            "class_cn": candidate["class_cn"],
            "bbox_original": [float(value) for value in candidate["bbox_original"]],
            "bbox_corrected": [float(value) for value in candidate["bbox_corrected"]],
            "calibrated_confidence": calibrated_confidence,
            "initial_confidence": float(candidate["initial_confidence"]),
            "position_error": float(1.0 - iou_after),
            "iou_before": iou_before,
            "iou_after": iou_after,
            "iou_gain": float(iou_gain),
            "displacement_px": shift_px,
            "trigger_codes": trigger_codes,
            "trigger_reasons": [TRIGGER_LABELS[code] for code in trigger_codes],
        }
        items.append(item)
    items.sort(
        key=lambda item: (
            item["calibrated_confidence"],
            -item["position_error"],
            item["candidate_id"],
        )
    )
    for index, item in enumerate(items, start=1):
        item["review_priority"] = index

    by_class: dict[str, Any] = {}
    for class_name in CLASSES:
        class_items = [item for item in items if item["class"] == class_name]
        by_class[class_name] = {
            "count": len(class_items),
            "trigger_counts": {
                code: sum(1 for item in class_items if code in item["trigger_codes"])
                for code in TRIGGER_LABELS
            },
        }
    threshold_config = {
        "confidence_threshold": float(confidence_threshold),
        "location_iou_threshold": float(location_iou_threshold),
        "min_iou_gain": float(min_iou_gain),
        "max_shift_px": float(max_shift_px),
    }
    review_version = fingerprint(
        {
            "parameters_version": located.get("parameters_version"),
            "thresholds": threshold_config,
            "items": [
                {
                    "candidate_id": item["candidate_id"],
                    "bbox_corrected": item["bbox_corrected"],
                    "calibrated_confidence": item["calibrated_confidence"],
                    "position_error": item["position_error"],
                    "trigger_codes": item["trigger_codes"],
                }
                for item in items
            ],
        }
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "artifact": "low_confidence_review_queue",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "role": located.get("role"),
        "parameters_version": located.get("parameters_version"),
        "review_version": review_version,
        "thresholds": threshold_config,
        "sort_order": "calibrated_confidence_ascending",
        "candidate_count": int(located.get("candidate_count", 0)),
        "review_count": len(items),
        "by_class": by_class,
        "trigger_labels": TRIGGER_LABELS,
        "items": items,
    }


def write_review_artifact(
    path: str | Path, review_payload: dict[str, Any]
) -> None:
    write_json(path, review_payload)
