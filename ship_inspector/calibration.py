from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .constants import (
    CLASSES,
    DEFAULT_ECE_BINS,
    DEFAULT_MATCH_IOU,
    DEFAULT_MIN_CLASS_SAMPLES,
    SCHEMA_VERSION,
)
from .detector import (
    annotate_matches,
    detect_manifest_images,
    load_annotation_by_image,
)
from .util import (
    BusinessError,
    clamp,
    fingerprint,
    logit,
    read_json,
    sigmoid,
    write_json,
)


def _nll(confidences: np.ndarray, labels: np.ndarray, temperature: float) -> float:
    logits = np.log(np.clip(confidences, 1e-6, 1 - 1e-6) / np.clip(1 - confidences, 1e-6, 1))
    scaled = sigmoid(logits / max(float(temperature), 1e-9))
    scaled = np.clip(scaled, 1e-9, 1 - 1e-9)
    return float(-np.mean(labels * np.log(scaled) + (1 - labels) * np.log(1 - scaled)))


def fit_temperature(
    confidences: Iterable[float],
    labels: Iterable[int | bool],
    min_samples: int = DEFAULT_MIN_CLASS_SAMPLES,
    lower: float = 0.05,
    upper: float = 20.0,
) -> dict[str, Any]:
    probabilities = np.asarray(list(confidences), dtype=np.float64)
    outcomes = np.asarray(list(labels), dtype=np.float64)
    if probabilities.size != outcomes.size:
        raise BusinessError("温度校准的分数与标签数量不一致")
    if probabilities.size == 0:
        return {
            "status": "fallback",
            "temperature": 1.0,
            "reason_code": "empty_samples",
            "reason": "该类别没有可用候选样本，回退未校准置信度。",
            "n_samples": 0,
            "n_positive": 0,
            "scores_identical": True,
        }
    score_min = float(probabilities.min())
    score_max = float(probabilities.max())
    identical = np.allclose(probabilities, probabilities[0], atol=1e-12, rtol=0.0)
    payload: dict[str, Any] = {
        "status": "fallback",
        "temperature": 1.0,
        "reason_code": None,
        "reason": None,
        "n_samples": int(probabilities.size),
        "n_positive": int(outcomes.sum()),
        "score_min": score_min,
        "score_max": score_max,
        "scores_identical": bool(identical),
        "search_bounds": [float(lower), float(upper)],
    }
    if probabilities.size < min_samples:
        payload.update(
            {
                "reason_code": "insufficient_samples",
                "reason": (
                    f"该类别仅 {probabilities.size} 个校准样本，少于最低要求 "
                    f"{min_samples}，不可校准并回退未校准置信度。"
                ),
            }
        )
        return payload
    if identical:
        payload.update(
            {
                "reason_code": "identical_scores",
                "reason": "该类别候选分数全部雷同，温度缩放无法改善可靠性，回退未校准置信度。",
            }
        )
        return payload

    if not np.any(outcomes > 0) or not np.any(outcomes < 1):
        payload["outcome_diversity_warning"] = "校准样本只有单一正确/错误结局，温度拟合可能退化。"

    log_lower = math.log(lower)
    log_upper = math.log(upper)
    golden = (math.sqrt(5.0) - 1.0) / 2.0
    left = log_lower
    right = log_upper
    probe_left = right - golden * (right - left)
    probe_right = left + golden * (right - left)
    value_left = _nll(probabilities, outcomes, math.exp(probe_left))
    value_right = _nll(probabilities, outcomes, math.exp(probe_right))
    for _ in range(96):
        if value_left <= value_right:
            right = probe_right
            probe_right = probe_left
            value_right = value_left
            probe_left = right - golden * (right - left)
            value_left = _nll(probabilities, outcomes, math.exp(probe_left))
        else:
            left = probe_left
            probe_left = probe_right
            value_left = value_right
            probe_right = left + golden * (right - left)
            value_right = _nll(probabilities, outcomes, math.exp(probe_right))
    temperature = math.exp((left + right) / 2.0)
    temperature = float(clamp(temperature, lower, upper))
    payload.update(
        {
            "status": "calibrated",
            "temperature": temperature,
            "nll": _nll(probabilities, outcomes, temperature),
            "reason_code": None,
            "reason": None,
        }
    )
    return payload


def apply_temperature(confidence: float, calibration: dict[str, Any]) -> float:
    if calibration.get("status") != "calibrated":
        return float(confidence)
    temperature = float(calibration.get("temperature", 1.0))
    probability = clamp(float(confidence), 1e-6, 1 - 1e-6)
    scaled_logit = logit(probability) / max(temperature, 1e-9)
    return float(1.0 / (1.0 + math.exp(-clamp(scaled_logit, -60.0, 60.0))))


def reliability_curve(
    confidences: Iterable[float],
    labels: Iterable[int | bool],
    bin_count: int = DEFAULT_ECE_BINS,
) -> dict[str, Any]:
    probabilities = np.asarray(list(confidences), dtype=np.float64)
    outcomes = np.asarray(list(labels), dtype=np.float64)
    if probabilities.size != outcomes.size:
        raise BusinessError("可靠性曲线的分数与标签数量不一致")
    bin_count = max(1, int(bin_count))
    edges = [index / bin_count for index in range(bin_count + 1)]
    counts = np.zeros(bin_count, dtype=np.int64)
    confidence_sums = np.zeros(bin_count, dtype=np.float64)
    correct_sums = np.zeros(bin_count, dtype=np.float64)
    if probabilities.size:
        indices = np.clip(
            np.floor(probabilities * bin_count).astype(np.int64), 0, bin_count - 1
        )
        for index, probability, outcome in zip(indices, probabilities, outcomes):
            counts[index] += 1
            confidence_sums[index] += probability
            correct_sums[index] += outcome
    bins = []
    ece = 0.0
    total = int(probabilities.size)
    for index in range(bin_count):
        count = int(counts[index])
        if count == 0:
            bins.append(
                {
                    "index": index,
                    "lower": edges[index],
                    "upper": edges[index + 1],
                    "count": 0,
                    "mean_confidence": None,
                    "accuracy": None,
                }
            )
            continue
        mean_confidence = float(confidence_sums[index] / count)
        accuracy = float(correct_sums[index] / count)
        ece += (count / total) * abs(accuracy - mean_confidence)
        bins.append(
            {
                "index": index,
                "lower": edges[index],
                "upper": edges[index + 1],
                "count": count,
                "mean_confidence": mean_confidence,
                "accuracy": accuracy,
            }
        )
    return {
        "bin_count": bin_count,
        "bin_edges": edges,
        "bins": bins,
        "ece": float(ece),
        "sample_count": total,
        "mean_confidence": float(probabilities.mean()) if total else 0.0,
        "accuracy": float(outcomes.mean()) if total else 0.0,
    }


def _combined_reliability(
    candidates: list[dict[str, Any]],
    class_calibrations: dict[str, dict[str, Any]],
    bin_count: int,
    calibrated: bool,
) -> dict[str, Any]:
    confidences: list[float] = []
    labels: list[int] = []
    for candidate in candidates:
        raw = float(candidate["initial_confidence"])
        if calibrated:
            confidences.append(
                apply_temperature(raw, class_calibrations[candidate["class"]])
            )
        else:
            confidences.append(raw)
        labels.append(1 if candidate.get("is_correct") else 0)
    return reliability_curve(confidences, labels, bin_count)


def build_calibration(
    manifest_path: str | Path,
    split_path: str | Path,
    data_root: str | Path,
    match_iou: float = DEFAULT_MATCH_IOU,
    min_class_samples: int = DEFAULT_MIN_CLASS_SAMPLES,
    bin_count: int = DEFAULT_ECE_BINS,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    manifest = read_json(manifest_path, "合成数据 manifest")
    split = read_json(split_path, "数据划分")
    calibration_ids = list(split.get("calibration_image_ids", []))
    test_ids = list(split.get("test_image_ids", []))
    if not calibration_ids:
        raise BusinessError("校准集为空")
    if set(calibration_ids) & set(test_ids):
        raise BusinessError("校准集与测试集重叠，拒绝拟合")

    calibration_candidates = detect_manifest_images(
        manifest_path, data_root, calibration_ids
    )
    test_candidates = detect_manifest_images(manifest_path, data_root, test_ids)
    annotations = load_annotation_by_image(
        manifest_path, data_root, calibration_ids
    )
    calibration_candidates = annotate_matches(
        calibration_candidates, annotations, match_iou
    )
    test_candidates = annotate_matches(
        test_candidates,
        load_annotation_by_image(manifest_path, data_root, test_ids),
        match_iou,
    )

    class_calibrations: dict[str, dict[str, Any]] = {}
    fallback_classes: list[dict[str, str]] = []
    for class_name in CLASSES:
        class_candidates = [
            candidate
            for candidate in calibration_candidates
            if candidate["class"] == class_name
        ]
        fit = fit_temperature(
            [candidate["initial_confidence"] for candidate in class_candidates],
            [1 if candidate["is_correct"] else 0 for candidate in class_candidates],
            min_samples=min_class_samples,
        )
        class_calibrations[class_name] = fit
        if fit["status"] != "calibrated":
            fallback_classes.append(
                {
                    "class": class_name,
                    "reason_code": str(fit["reason_code"]),
                    "reason": str(fit["reason"]),
                }
            )

    before_overall = _combined_reliability(
        calibration_candidates, class_calibrations, bin_count, calibrated=False
    )
    after_overall = _combined_reliability(
        calibration_candidates, class_calibrations, bin_count, calibrated=True
    )
    by_class: dict[str, Any] = {}
    for class_name in CLASSES:
        class_candidates = [
            candidate
            for candidate in calibration_candidates
            if candidate["class"] == class_name
        ]
        before = _combined_reliability(
            class_candidates, class_calibrations, bin_count, calibrated=False
        )
        after = _combined_reliability(
            class_candidates, class_calibrations, bin_count, calibrated=True
        )
        by_class[class_name] = {
            "calibration": class_calibrations[class_name],
            "before": before,
            "after": after,
            "ece_reduction": before["ece"] - after["ece"],
        }

    version_payload = {
        class_name: {
            "status": calibration["status"],
            "temperature": calibration["temperature"],
        }
        for class_name, calibration in class_calibrations.items()
    }
    version = fingerprint(version_payload)
    calibration_payload = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "temperature_calibration",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "parameter_version": version,
        "match_iou": float(match_iou),
        "min_class_samples": int(min_class_samples),
        "bin_count": int(bin_count),
        "calibration_image_ids": calibration_ids,
        "test_image_ids": test_ids,
        "class_parameters": class_calibrations,
        "fallback_classes": fallback_classes,
        "reliability": {
            "overall": {
                "before": before_overall,
                "after": after_overall,
                "ece_reduction": before_overall["ece"] - after_overall["ece"],
            },
            "by_class": by_class,
        },
    }
    for candidate in calibration_candidates:
        candidate["calibrated_confidence"] = apply_temperature(
            candidate["initial_confidence"],
            class_calibrations[candidate["class"]],
        )
    for candidate in test_candidates:
        candidate["calibrated_confidence"] = apply_temperature(
            candidate["initial_confidence"],
            class_calibrations[candidate["class"]],
        )
    return calibration_payload, calibration_candidates, test_candidates


def write_candidate_artifact(
    path: str | Path,
    role: str,
    candidates: list[dict[str, Any]],
    split_ids: list[str],
) -> None:
    grouped_by_class = {
        class_name: [
            candidate
            for candidate in candidates
            if candidate["class"] == class_name
        ]
        for class_name in CLASSES
    }
    payload = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "defect_candidates",
        "role": role,
        "image_ids": split_ids,
        "candidate_count": len(candidates),
        "by_class_counts": {
            class_name: sum(
                1 for candidate in candidates if candidate["class"] == class_name
            )
            for class_name in CLASSES
        },
        "grouped_by_class": grouped_by_class,
        "candidates": candidates,
    }
    write_json(path, payload)
