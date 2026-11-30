"""主流水线编排：训练校准、增量预测与报告组装。"""

from __future__ import annotations

import os

import numpy as np

from . import features
from . import model, reporting
from .io_manifest import LoadResult, load_manifest, read_classes
from .snapshot import (
    Snapshot,
    build_snapshot,
    compute_labeled_fingerprint,
    load_snapshot,
    save_snapshot,
)

FALLBACK_NOTE = "不可校准，回退为 T=1.0 的未校准 softmax 置信度"


def _base_dir(manifest_path: str) -> str:
    return os.path.dirname(os.path.abspath(manifest_path))


def load_cost_config(path: str | None) -> dict:
    defaults = {
        "good_label": "good",
        "cost_good": 10.0,
        "cost_miss": 20.0,
        "cost_reject": 1.0,
    }
    if path and os.path.isfile(path):
        import json

        with open(path, "r", encoding="utf-8") as handle:
            user = json.load(handle)
        unknown = set(user) - set(defaults)
        if unknown:
            raise ValueError(f"成本配置含未知字段: {sorted(unknown)}")
        defaults.update(user)
    return defaults


def _prototype_dispersions(prototypes: list[model.Prototype]) -> list[dict]:
    return [
        {
            "label": item.label,
            "dispersion": reporting.fixed(item.dispersion),
            "sample_count": item.sample_count,
            "single_sample": item.single_sample,
        }
        for item in prototypes
    ]


def _prediction_rows(
    result: LoadResult,
    distances: np.ndarray,
    probs: np.ndarray,
    proto_labels: list[str],
    threshold: float,
) -> list[dict]:
    predicted_indices = np.argmin(distances, axis=1)
    confidence = np.max(probs, axis=1)
    rows: list[dict] = []
    for index, path in enumerate(result.paths):
        rows.append(
            {
                "path": path,
                "predicted_label": proto_labels[int(predicted_indices[index])],
                "confidence": reporting.fixed(confidence[index]),
                "rejected": bool(confidence[index] < threshold),
                "distances": {
                    label: reporting.fixed(distances[index, j])
                    for j, label in enumerate(proto_labels)
                },
            }
        )
    return rows


def run_training(
    *,
    classes_path: str,
    labeled_manifest: str,
    target_manifest: str,
    calibration_manifest: str,
    cost: dict,
    snapshot_out: str | None,
) -> dict:
    classes = read_classes(classes_path)
    labeled = load_manifest(
        labeled_manifest,
        require_label=True,
        known_classes=classes,
        base_dir=_base_dir(labeled_manifest),
    )
    target = load_manifest(
        target_manifest,
        require_label=False,
        known_classes=None,
        base_dir=_base_dir(target_manifest),
    )
    calibration = load_manifest(
        calibration_manifest,
        require_label=True,
        known_classes=classes,
        base_dir=_base_dir(calibration_manifest),
    )
    if not labeled.embeddings:
        raise ValueError("标注清单无任何有效条目，无法训练")

    labeled_x = labeled.matrix()
    fingerprint = compute_labeled_fingerprint(
        labeled.paths, labeled.labels, labeled_x.astype(np.int64)
    )
    stats = model.compute_scale_stats(labeled_x)
    labeled_scaled = model.apply_scale(labeled_x, stats)
    prototypes = model.build_prototypes(
        labeled_scaled, labeled.labels, classes
    )
    proto_matrix, proto_labels = model.prototype_matrix(prototypes)

    target_scaled = model.apply_scale(target.matrix(), stats)
    target_distances = (
        model.distances_to_prototypes(target_scaled, proto_matrix)
        if target_scaled.shape[0]
        else np.empty((0, len(proto_labels)))
    )

    if calibration.embeddings:
        cal_scaled = model.apply_scale(calibration.matrix(), stats)
        cal_distances = model.distances_to_prototypes(cal_scaled, proto_matrix)
        cal_targets = np.asarray(
            [proto_labels.index(label) for label in calibration.labels],
            dtype=np.int64,
        )
    else:
        cal_distances = np.empty((0, len(proto_labels)))
        cal_targets = np.empty((0,), dtype=np.int64)

    temperature_fallback = False
    calibration_note = "温度在正参数区间内由有界一维搜索拟合"
    search_info: dict = {}
    try:
        temperature, search_info = model.fit_temperature(
            cal_distances, cal_targets
        )
    except model.CalibrationError as exc:
        temperature = 1.0
        temperature_fallback = True
        calibration_note = f"{FALLBACK_NOTE}（原因: {exc}）"
        search_info = {"search": "skipped", "bounds": None, "iterations": 0}

    cal_probs = model.softmax_from_distances(cal_distances, temperature)
    if calibration.embeddings:
        nll = model.negative_log_likelihood(
            cal_distances, cal_targets, temperature
        )
        ece = model.expected_calibration_error(cal_probs, cal_targets)
    else:
        nll, ece = 0.0, 0.0

    good_index = (
        proto_labels.index(cost["good_label"])
        if cost["good_label"] in proto_labels
        else None
    )
    threshold_note = ""
    try:
        decision = model.select_rejection_threshold(
            cal_probs,
            cal_targets,
            good_index,
            cost_good=float(cost["cost_good"]),
            cost_miss=float(cost["cost_miss"]),
            cost_reject=float(cost["cost_reject"]),
        )
    except model.CalibrationError as exc:
        decision = model.RejectionDecision(
            threshold=0.0,
            reject_rate=0.0,
            expected_cost=0.0,
            candidates=[],
        )
        threshold_note = f"；阈值不可选（{exc}），回退阈值 0.0（不拒识）"

    target_probs = model.softmax_from_distances(
        target_distances, temperature
    )
    predictions = _prediction_rows(
        target, target_distances, target_probs, proto_labels, decision.threshold
    )

    report = {
        "schema": "qc-proto-report",
        "extractor_id": features.EXTRACTOR_ID,
        "embedding_dim": labeled_x.shape[1],
        "labeled_fingerprint": fingerprint,
        "classes": proto_labels,
        "entry_errors": {
            "labeled": [item.as_dict() for item in labeled.errors],
            "target": [item.as_dict() for item in target.errors],
            "calibration": [item.as_dict() for item in calibration.errors],
        },
        "scale_stats": {
            "median": [reporting.fixed(value) for value in stats.median],
            "mad": [reporting.fixed(value) for value in stats.mad],
            "source": "labeled_only",
        },
        "prototypes": _prototype_dispersions(prototypes),
        "calibration": {
            "calibratable": not temperature_fallback,
            "temperature": reporting.fixed(temperature),
            "temperature_fallback": temperature_fallback,
            "calibration_note": calibration_note + threshold_note,
            "fallback": FALLBACK_NOTE if temperature_fallback else "none",
            "search": search_info,
            "nll": reporting.fixed(nll),
            "ece": reporting.fixed(ece),
            "calibration_size": len(calibration.paths),
        },
        "rejection": {
            "threshold": reporting.fixed(decision.threshold),
            "reject_rate": reporting.fixed(decision.reject_rate),
            "expected_cost": reporting.fixed(decision.expected_cost),
            "cost_params": {
                key: (reporting.fixed(value) if isinstance(value, float) else value)
                for key, value in cost.items()
            },
        },
        "predictions": predictions,
    }

    if snapshot_out:
        snapshot = build_snapshot(
            labeled_fingerprint=fingerprint,
            classes=proto_labels,
            good_label=cost["good_label"],
            stats=stats,
            prototypes=prototypes,
            temperature=temperature,
            temperature_fallback=temperature_fallback,
            calibration_note=calibration_note,
            threshold=decision.threshold,
            cost_params=cost,
        )
        save_snapshot(snapshot, snapshot_out)
        report["snapshot"] = {
            "path": snapshot_out,
            "schema_version": snapshot.schema_version,
        }
    return report


def run_snapshot_predict(
    *,
    classes_path: str,
    labeled_manifest: str,
    target_manifest: str,
    snapshot_path: str,
) -> dict:
    """只加载快照对增量待分类图像做预测，不重新拟合任何统计量。"""
    classes = read_classes(classes_path)
    snapshot = _load_verified_snapshot(labeled_manifest, snapshot_path, classes)
    stats = snapshot.scale_stats()
    prototypes = snapshot.prototype_objects()
    proto_matrix, proto_labels = model.prototype_matrix(prototypes)

    target = load_manifest(
        target_manifest,
        require_label=False,
        known_classes=None,
        base_dir=_base_dir(target_manifest),
    )
    target_scaled = model.apply_scale(target.matrix(), stats)
    distances = model.distances_to_prototypes(target_scaled, proto_matrix)
    probs = model.softmax_from_distances(distances, snapshot.temperature)
    predictions = _prediction_rows(
        target, distances, probs, proto_labels, snapshot.threshold
    )
    return {
        "schema": "qc-proto-snapshot-predict",
        "snapshot_version": snapshot.schema_version,
        "extractor_id": snapshot.extractor_id,
        "embedding_dim": snapshot.embedding_dim,
        "labeled_fingerprint": snapshot.labeled_fingerprint,
        "classes": proto_labels,
        "prototypes": _prototype_dispersions(prototypes),
        "temperature": reporting.fixed(snapshot.temperature),
        "temperature_fallback": snapshot.temperature_fallback,
        "calibration_note": snapshot.calibration_note,
        "threshold": reporting.fixed(snapshot.threshold),
        "entry_errors": [item.as_dict() for item in target.errors],
        "predictions": predictions,
    }


def _load_verified_snapshot(
    labeled_manifest: str, snapshot_path: str, classes: list[str]
) -> Snapshot:
    labeled = load_manifest(
        labeled_manifest,
        require_label=True,
        known_classes=classes,
        base_dir=_base_dir(labeled_manifest),
    )
    if not labeled.embeddings:
        raise ValueError("标注清单无任何有效条目，无法核对快照指纹")
    fingerprint = compute_labeled_fingerprint(
        labeled.paths, labeled.labels, labeled.matrix().astype(np.int64)
    )
    return load_snapshot(snapshot_path, fingerprint)
