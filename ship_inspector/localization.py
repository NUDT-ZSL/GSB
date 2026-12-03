from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .constants import (
    CLASSES,
    DEFAULT_MATCH_IOU,
    DEFAULT_REGRESSION_IOU,
    SCHEMA_VERSION,
)
from .util import (
    BusinessError,
    bbox_shift,
    best_match,
    box_iou,
    clamp,
    fingerprint,
    read_json,
    write_json,
)

PARAMETER_NAMES = ("center_dx", "center_dy", "scale_w", "scale_h")
PARAMETER_BOUNDS = {
    "center_dx": (-0.35, 0.35),
    "center_dy": (-0.35, 0.35),
    "scale_w": (0.25, 1.80),
    "scale_h": (0.25, 1.80),
}
INITIAL_PARAMETERS = (0.0, 0.0, 1.0, 1.0)


def _clamp_parameters(values: Sequence[float]) -> tuple[float, float, float, float]:
    return tuple(
        clamp(float(value), *PARAMETER_BOUNDS[name])
        for name, value in zip(PARAMETER_NAMES, values)
    )


def transform_box(
    bbox: Sequence[float],
    parameters: Sequence[float],
    image_width: int | None = None,
    image_height: int | None = None,
) -> list[float]:
    x1, y1, x2, y2 = (float(value) for value in bbox)
    center_dx, center_dy, scale_w, scale_h = _clamp_parameters(parameters)
    center_x = (x1 + x2) / 2.0
    center_y = (y1 + y2) / 2.0
    width = max(1.0, x2 - x1)
    height = max(1.0, y2 - y1)
    corrected_center_x = center_x + center_dx * width
    corrected_center_y = center_y + center_dy * height
    corrected_width = max(1.0, width * scale_w)
    corrected_height = max(1.0, height * scale_h)
    corrected = [
        corrected_center_x - corrected_width / 2.0,
        corrected_center_y - corrected_height / 2.0,
        corrected_center_x + corrected_width / 2.0,
        corrected_center_y + corrected_height / 2.0,
    ]
    if image_width is not None and image_height is not None:
        corrected[0] = max(0.0, corrected[0])
        corrected[1] = max(0.0, corrected[1])
        corrected[2] = min(float(image_width), corrected[2])
        corrected[3] = min(float(image_height), corrected[3])
        if corrected[2] <= corrected[0]:
            corrected[2] = min(float(image_width), corrected[0] + 1.0)
        if corrected[3] <= corrected[1]:
            corrected[3] = min(float(image_height), corrected[1] + 1.0)
    return corrected


def _mean_target_iou(
    parameters: Sequence[float],
    pairs: list[tuple[Sequence[float], Sequence[float]]],
) -> float:
    ious = [
        box_iou(transform_box(candidate_box, parameters), target_box)
        for candidate_box, target_box in pairs
    ]
    return float(np.mean(ious)) if ious else 0.0


def fit_class_parameters(
    pairs: list[tuple[Sequence[float], Sequence[float]]],
    max_iterations: int = 14,
) -> dict[str, Any]:
    if not pairs:
        return {
            "status": "fallback",
            "reason_code": "no_matched_boxes",
            "reason": "该类别没有达到匹配阈值的标注框，位置参数回退为恒等变换。",
            "parameters": {
                "center_dx": 0.0,
                "center_dy": 0.0,
                "scale_w": 1.0,
                "scale_h": 1.0,
            },
            "n_pairs": 0,
            "mean_iou_before": 0.0,
            "mean_iou_after": 0.0,
        }
    if len(pairs) < 2:
        before_iou = _mean_target_iou(INITIAL_PARAMETERS, pairs)
        return {
            "status": "fallback",
            "reason_code": "insufficient_matched_boxes",
            "reason": "该类别仅有一个匹配框，无法稳定回归位置参数，回退为恒等变换。",
            "parameters": {
                "center_dx": 0.0,
                "center_dy": 0.0,
                "scale_w": 1.0,
                "scale_h": 1.0,
            },
            "n_pairs": len(pairs),
            "mean_iou_before": before_iou,
            "mean_iou_after": before_iou,
        }

    parameters = np.asarray(INITIAL_PARAMETERS, dtype=np.float64)
    best_iou = _mean_target_iou(parameters, pairs)
    steps = np.asarray([0.10, 0.10, 0.12, 0.12], dtype=np.float64)
    step_floor = np.asarray([0.0015, 0.0015, 0.002, 0.002], dtype=np.float64)
    iteration_count = 0
    for _ in range(max_iterations):
        improved_any = False
        for index in range(parameters.size):
            local_best_value = parameters[index]
            local_best_iou = best_iou
            for direction in (-1.0, 1.0):
                trial = parameters.copy()
                trial[index] += direction * steps[index]
                trial = np.asarray(_clamp_parameters(trial), dtype=np.float64)
                trial_iou = _mean_target_iou(trial, pairs)
                if trial_iou > local_best_iou + 1e-12:
                    local_best_iou = trial_iou
                    local_best_value = trial[index]
            if local_best_iou > best_iou + 1e-12:
                parameters[index] = local_best_value
                best_iou = local_best_iou
                improved_any = True
        steps *= 0.62
        iteration_count += 1
        if not improved_any and np.all(steps <= step_floor):
            break
    parameters = _clamp_parameters(parameters)
    iou_before = _mean_target_iou(INITIAL_PARAMETERS, pairs)
    iou_after = _mean_target_iou(parameters, pairs)
    return {
        "status": "fitted",
        "reason_code": None,
        "reason": None,
        "parameters": {
            "center_dx": float(parameters[0]),
            "center_dy": float(parameters[1]),
            "scale_w": float(parameters[2]),
            "scale_h": float(parameters[3]),
        },
        "parameter_bounds": {
            key: list(value) for key, value in PARAMETER_BOUNDS.items()
        },
        "n_pairs": len(pairs),
        "mean_iou_before": float(iou_before),
        "mean_iou_after": float(iou_after),
        "mean_iou_gain": float(iou_after - iou_before),
        "iterations": iteration_count,
        "objective": "mean_iou_to_matched_annotation",
    }


def fit_localization(
    calibration_candidates: list[dict[str, Any]],
    regression_iou: float = DEFAULT_REGRESSION_IOU,
) -> dict[str, Any]:
    class_results: dict[str, Any] = {}
    parameters_by_class: dict[str, list[float]] = {}
    for class_name in CLASSES:
        pairs: list[tuple[Sequence[float], Sequence[float]]] = []
        for candidate in calibration_candidates:
            if candidate["class"] != class_name:
                continue
            if candidate.get("match_iou", 0.0) < regression_iou:
                continue
            if candidate.get("matched_annotation_id") is None:
                continue
            pairs.append((candidate["bbox"], candidate["_target_bbox"]))
        fit = fit_class_parameters(pairs)
        class_results[class_name] = fit
        params = fit["parameters"]
        parameters_by_class[class_name] = [
            params["center_dx"],
            params["center_dy"],
            params["scale_w"],
            params["scale_h"],
        ]
    localization_version = fingerprint(
        {
            class_name: class_results[class_name]["parameters"]
            for class_name in CLASSES
        }
    )
    return {
        "class_results": class_results,
        "parameters_by_class": parameters_by_class,
        "localization_version": localization_version,
    }


def _candidate_stats(
    candidates: list[dict[str, Any]],
    match_iou: float,
) -> dict[str, Any]:
    by_class: dict[str, Any] = {}
    for class_name in CLASSES:
        entries = [
            candidate for candidate in candidates if candidate["class"] == class_name
        ]
        matched_before = [
            candidate for candidate in entries if candidate["iou_before"] >= match_iou
        ]
        matched_after = [
            candidate for candidate in entries if candidate["iou_after"] >= match_iou
        ]
        by_class[class_name] = {
            "candidate_count": len(entries),
            "mean_iou_before": float(
                np.mean([candidate["iou_before"] for candidate in entries])
            )
            if entries
            else 0.0,
            "mean_iou_after": float(
                np.mean([candidate["iou_after"] for candidate in entries])
            )
            if entries
            else 0.0,
            "matched_iou_before": float(
                np.mean([candidate["iou_before"] for candidate in matched_before])
            )
            if matched_before
            else 0.0,
            "matched_iou_after": float(
                np.mean([candidate["iou_after"] for candidate in matched_before])
            )
            if matched_before
            else 0.0,
            "true_positive_count_before": len(matched_before),
            "true_positive_count_after": len(matched_after),
            "mean_shift_px": float(
                np.mean([candidate["shift_px"] for candidate in entries])
            )
            if entries
            else 0.0,
        }
    entries = candidates
    return {
        "by_class": by_class,
        "candidate_count": len(entries),
        "mean_iou_before": float(
            np.mean([candidate["iou_before"] for candidate in entries])
        )
        if entries
        else 0.0,
        "mean_iou_after": float(
            np.mean([candidate["iou_after"] for candidate in entries])
        )
        if entries
        else 0.0,
    }


def apply_localization(
    candidates: list[dict[str, Any]],
    class_results: dict[str, Any],
    parameters_by_class: dict[str, list[float]],
    annotation_by_image: dict[str, list[dict[str, Any]]],
    image_sizes: dict[str, tuple[int, int]],
    regression_iou: float,
    match_iou: float,
) -> list[dict[str, Any]]:
    located: list[dict[str, Any]] = []
    for candidate in candidates:
        class_name = candidate["class"]
        parameters = parameters_by_class[class_name]
        width, height = image_sizes[candidate["image_id"]]
        corrected_box = transform_box(
            candidate["bbox"], parameters, width, height
        )
        annotations = annotation_by_image.get(candidate["image_id"], [])
        _, iou_before = best_match(candidate["bbox"], annotations, class_name)
        match_after, iou_after = best_match(corrected_box, annotations, class_name)
        item = dict(candidate)
        item["bbox_original"] = list(candidate["bbox"])
        item["bbox_corrected"] = corrected_box
        item["shift_px"] = float(bbox_shift(candidate["bbox"], corrected_box))
        item["iou_before"] = float(iou_before)
        item["iou_after"] = float(iou_after)
        item["position_error"] = float(1.0 - iou_after)
        item["iou_gain"] = float(iou_after - iou_before)
        item["matched_annotation_id_after"] = (
            match_after["annotation_id"] if match_after else None
        )
        item["is_true_positive_after"] = bool(
            match_after is not None and iou_after >= match_iou
        )
        item["location_parameters"] = {
            "center_dx": parameters[0],
            "center_dy": parameters[1],
            "scale_w": parameters[2],
            "scale_h": parameters[3],
        }
        item["extrapolated"] = bool(
            candidate.get("matched_annotation_id") is None
            or float(candidate.get("match_iou", 0.0)) < regression_iou
        )
        item["class_parameter_status"] = class_results[class_name]["status"]
        located.append(item)
    return located


def build_localization_artifacts(
    calibration_candidates_path: str | Path,
    test_candidates_path: str | Path,
    calibration_path: str | Path,
    manifest_path: str | Path,
    split_path: str | Path,
    data_root: str | Path,
    regression_iou: float = DEFAULT_REGRESSION_IOU,
    match_iou: float = DEFAULT_MATCH_IOU,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    calibration_candidates_payload = read_json(
        calibration_candidates_path, "校准候选框"
    )
    test_candidates_payload = read_json(test_candidates_path, "测试候选框")
    calibration_payload = read_json(calibration_path, "温度校准参数")
    manifest = read_json(manifest_path, "合成数据 manifest")
    split = read_json(split_path, "数据划分")
    records = {record["image_id"]: record for record in manifest["images"]}
    annotation_by_image: dict[str, list[dict[str, Any]]] = {}
    image_sizes: dict[str, tuple[int, int]] = {}
    for image_id, record in records.items():
        from .util import read_json as read_label_json

        label = read_label_json(Path(data_root) / record["label_path"], "缺陷标注")
        annotation_by_image[image_id] = label.get("annotations", [])
        image_sizes[image_id] = (int(record["width"]), int(record["height"]))

    calibration_candidates = []
    for candidate in calibration_candidates_payload["candidates"]:
        item = dict(candidate)
        annotations_for_id = annotation_by_image.get(candidate["image_id"], [])
        target = next(
            (
                annotation
                for annotation in annotations_for_id
                if annotation["annotation_id"] == candidate.get("matched_annotation_id")
            ),
            None,
        )
        if target is not None:
            item["_target_bbox"] = target["bbox"]
        calibration_candidates.append(item)
    fitted = fit_localization(calibration_candidates, regression_iou)

    located_calibration = apply_localization(
        [candidate for candidate in calibration_candidates_payload["candidates"]],
        fitted["class_results"],
        fitted["parameters_by_class"],
        annotation_by_image,
        image_sizes,
        regression_iou,
        match_iou,
    )
    located_test = apply_localization(
        test_candidates_payload["candidates"],
        fitted["class_results"],
        fitted["parameters_by_class"],
        annotation_by_image,
        image_sizes,
        regression_iou,
        match_iou,
    )
    parameters_version = fingerprint(
        {
            "temperature_parameter_version": calibration_payload["parameter_version"],
            "localization_version": fitted["localization_version"],
        }
    )
    localization_payload = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "class_bbox_regression",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "parameters_version": parameters_version,
        "temperature_parameter_version": calibration_payload["parameter_version"],
        "localization_version": fitted["localization_version"],
        "regression_iou": float(regression_iou),
        "match_iou": float(match_iou),
        "parameterization": [
            "center_dx",
            "center_dy",
            "scale_w",
            "scale_h",
        ],
        "class_parameters": fitted["class_results"],
    }
    calibration_stats = _candidate_stats(located_calibration, match_iou)
    test_stats = _candidate_stats(located_test, match_iou)
    calibration_artifact = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "located_candidates",
        "role": "calibration",
        "parameters_version": parameters_version,
        "image_ids": split.get("calibration_image_ids", []),
        "candidate_count": len(located_calibration),
        "summary": calibration_stats,
        "candidates": located_calibration,
    }
    test_artifact = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "located_candidates",
        "role": "test",
        "parameters_version": parameters_version,
        "image_ids": split.get("test_image_ids", []),
        "candidate_count": len(located_test),
        "summary": test_stats,
        "candidates": located_test,
    }
    return localization_payload, calibration_artifact, test_artifact
