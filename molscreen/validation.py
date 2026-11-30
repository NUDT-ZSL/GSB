from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError
from .features import FeatureEngine
from .io_utils import (
    combined_fingerprint,
    read_dataset,
    sha256_file,
    write_csv,
    write_json,
    write_text,
)
from .model import load_model, model_fingerprint, regression_metrics
from .normalization import StructureNormalizer
from .reports import enrich_errors, validation_report_text
from .screening import (
    predict_prepared,
    prepare_dataset,
    rank_candidates,
    uncertainty_distribution,
    utc_now,
)


def _average_rank(values: np.ndarray) -> np.ndarray:
    order = np.argsort(values, kind="stable")
    ranks = np.empty(values.size, dtype=float)
    sorted_values = values[order]
    start = 0
    while start < values.size:
        end = start + 1
        while end < values.size and sorted_values[end] == sorted_values[start]:
            end += 1
        average = (start + end - 1) / 2.0 + 1.0
        ranks[order[start:end]] = average
        start = end
    return ranks


def spearman_correlation(actual: np.ndarray, predicted: np.ndarray) -> float | None:
    if actual.size < 2 or predicted.size != actual.size:
        return None
    rank_actual = _average_rank(actual)
    rank_predicted = _average_rank(predicted)
    if np.std(rank_actual) < 1e-12 or np.std(rank_predicted) < 1e-12:
        return None
    return float(np.corrcoef(rank_actual, rank_predicted)[0, 1])


def _validate_activity_threshold(value: float | None) -> float | None:
    if value is None:
        return None
    if not math.isfinite(float(value)):
        raise BusinessError("E_THRESHOLD_INVALID", "高活性阈值必须是有限数值。")
    return float(value)


def run_validation(
    model_path: str | Path,
    dataset_path: str | Path,
    output_dir: str | Path,
    top_k: int = 5,
    activity_threshold: float | None = None,
    uncertainty_penalty: float = 1.0,
    ood_z_threshold: float = 3.0,
    min_mw: float = 10.0,
    max_mw: float = 2000.0,
) -> dict[str, Any]:
    if top_k < 0:
        raise BusinessError("E_TOP_K_INVALID", "Top-K 必须是非负整数。")
    if not math.isfinite(float(uncertainty_penalty)):
        raise BusinessError("E_THRESHOLD_INVALID", "不确定性惩罚系数必须是有限数值。")
    if uncertainty_penalty < 0:
        raise BusinessError("E_THRESHOLD_INVALID", "不确定性惩罚系数不能为负。")
    activity_threshold = _validate_activity_threshold(activity_threshold)

    model_path = Path(model_path)
    model = load_model(model_path)
    model_sha256 = sha256_file(model_path)
    model_content_fingerprint = model_fingerprint(model)
    dataset = read_dataset(dataset_path, role="validation", require_smiles=True)
    if not dataset.records:
        raise BusinessError(
            "E_EMPTY_VALIDATION_LIBRARY",
            "独立校验集没有分子行。",
            details={"path": str(dataset.path)},
        )

    feature_engine = FeatureEngine()
    if model.get("feature_names") != feature_engine.feature_names:
        raise BusinessError(
            "E_FEATURE_SCHEMA_MISMATCH",
            "模型特征定义与当前校验流水线不一致。",
            details={
                "model_feature_count": len(model.get("feature_names", [])),
                "current_feature_count": len(feature_engine.feature_names),
            },
        )
    prepared = prepare_dataset(
        dataset,
        StructureNormalizer(),
        feature_engine,
        min_mw=min_mw,
        max_mw=max_mw,
    )
    predictions = predict_prepared(
        prepared,
        model,
        feature_engine,
        ood_z_threshold=ood_z_threshold,
    )
    by_id = {row["record_id"]: row for row in predictions}
    errors = list(prepared.errors)
    warnings = list(prepared.warnings)

    labeled_rows: list[dict[str, Any]] = []
    for item in prepared.records:
        if not item.ready:
            continue
        actual = item.record.target
        if actual is None and item.record.active is not None:
            actual = 1.0 if item.record.active else 0.0
        if actual is None:
            errors.append(
                {
                    "record_id": item.record.record_id,
                    "source_index": item.record.source_index,
                    "stage": "target",
                    "error_code": (
                        "E_INVALID_TARGET"
                        if item.record.target_raw not in (None, "")
                        else "E_MISSING_TARGET"
                    ),
                    "message": "校验分子缺少有限的目标值。",
                    "recommendation": None,
                }
            )
            continue
        prediction_row = by_id.get(item.record.record_id)
        if prediction_row is None:
            continue
        labeled_rows.append(
            {
                **prediction_row,
                "actual": float(actual),
                "dataset_active": item.record.active,
            }
        )
    if not labeled_rows:
        raise BusinessError(
            "E_EMPTY_VALIDATION_LIBRARY",
            "独立校验集没有同时具备结构、特征和真实目标值的分子。",
            details={"validation_errors": enrich_errors(errors)},
        )

    actual = np.asarray([row["actual"] for row in labeled_rows], dtype=float)
    predicted = np.asarray([row["prediction"] for row in labeled_rows], dtype=float)
    metrics = regression_metrics(actual, predicted)
    direction = model.get("target_direction", "higher_is_better")
    if direction not in {"higher_is_better", "lower_is_better"}:
        raise BusinessError("E_MODEL_INVALID", "模型目标方向字段无效。")
    sign = 1.0 if direction == "higher_is_better" else -1.0

    active_values = [row["dataset_active"] for row in labeled_rows]
    all_have_active = all(value is not None for value in active_values)
    if all_have_active:
        high_flags = [bool(value) for value in active_values]
        threshold_value = activity_threshold
        activity_mode = "dataset_active_label"
        if threshold_value is None:
            inactive = actual[[not flag for flag in high_flags]]
            active = actual[high_flags]
            if inactive.size and active.size:
                threshold_value = float((inactive.max() + active.min()) / 2.0)
            else:
                threshold_value = None
        for row, flag in zip(labeled_rows, high_flags):
            row["high_activity"] = flag
    elif activity_threshold is not None:
        high_flags = [sign * value >= sign * activity_threshold for value in actual]
        threshold_value = activity_threshold
        activity_mode = "user_supplied"
        for row, flag in zip(labeled_rows, high_flags):
            row["high_activity"] = bool(flag)
    else:
        quantile = 0.75 if direction == "higher_is_better" else 0.25
        threshold_value = float(np.quantile(actual, quantile))
        high_flags = [sign * value >= sign * threshold_value for value in actual]
        activity_mode = (
            "actual_quantile_75" if direction == "higher_is_better" else "actual_quantile_25"
        )
        for row, flag in zip(labeled_rows, high_flags):
            row["high_activity"] = bool(flag)

    true_high_ids = [
        str(row["record_id"]) for row in labeled_rows if row["high_activity"]
    ]
    top_k_effective = min(int(top_k), len(labeled_rows))
    ranking = rank_candidates(
        labeled_rows,
        direction=direction,
        threshold=None,
        top_k=top_k_effective,
        uncertainty_penalty=uncertainty_penalty,
        exclude_high_risk=False,
    )
    selected_ids = list(ranking["selected_ids"])
    hits = [record_id for record_id in selected_ids if record_id in set(true_high_ids)]
    hit_count = len(hits)
    recall = hit_count / len(true_high_ids) if true_high_ids else 0.0
    precision = hit_count / top_k_effective if top_k_effective else 0.0
    spearman = spearman_correlation(actual, predicted)
    ranking_eval = {
        "ranking_method": "priority_score_prediction_minus_uncertainty_penalty",
        "top_k_requested": int(top_k),
        "top_k_effective": top_k_effective,
        "top_k_ids": selected_ids,
        "true_high_activity_ids": true_high_ids,
        "hit_ids": hits,
        "hit_count": hit_count,
        "ranking_hit_rate_definition": (
            "top_k_true_high_activity_hits / total_true_high_activity_molecules"
        ),
        "ranking_hit_rate": float(recall),
        "recall_at_k": float(recall),
        "precision_at_k": float(precision),
        "spearman_correlation": spearman,
        "direction_adjusted_spearman": (
            sign * spearman if spearman is not None else None
        ),
    }
    for row in ranking["items"]:
        row["absolute_error"] = abs(row["prediction"] - row["actual"])
        row["squared_error"] = (row["prediction"] - row["actual"]) ** 2
    ranked_by_id = {row["record_id"]: row for row in ranking["items"]}
    molecules = []
    for record_id, row in ranked_by_id.items():
        molecules.append(
            {
                "record_id": record_id,
                "source_index": row["source_index"],
                "original_smiles": row["original_smiles"],
                "normalized_smiles": row["normalized_smiles"],
                "prediction": row["prediction"],
                "actual": row["actual"],
                "absolute_error": row["absolute_error"],
                "squared_error": row["squared_error"],
                "uncertainty": row["uncertainty"],
                "high_risk": row["high_risk"],
                "high_activity": row["high_activity"],
                "rank": row["rank"],
                "priority_score": row["priority_score"],
            }
        )

    config = {
        "top_k": int(top_k),
        "activity_threshold": activity_threshold,
        "uncertainty_penalty": uncertainty_penalty,
        "ood_z_threshold": ood_z_threshold,
        "min_mw": min_mw,
        "max_mw": max_mw,
    }
    data_fingerprint = combined_fingerprint(
        [
            {"role": "validation", "sha256": dataset.sha256},
            {"model_content_fingerprint": model_content_fingerprint},
            {"configuration": config},
        ]
    )
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    report = {
        "schema_version": "1.0",
        "report_type": "independent_validation",
        "status": "success",
        "run_id": "validate-" + data_fingerprint[:12],
        "generated_at": utc_now(),
        "data_fingerprint": data_fingerprint,
        "dataset": dataset.to_metadata(),
        "model": {
            "path": str(model_path),
            "sha256": model_sha256,
            "content_fingerprint": model_content_fingerprint,
            "target_name": model.get("target_name"),
            "target_direction": direction,
            "n_features": len(model.get("feature_names", [])),
        },
        "configuration": config,
        "activity_definition": {
            "mode": activity_mode,
            "direction": direction,
            "threshold": threshold_value,
            "high_activity_count": len(true_high_ids),
        },
        "normalization": prepared.summary,
        "metrics": metrics,
        "ranking_evaluation": ranking_eval,
        "molecules": molecules,
        "uncertainty_distribution": uncertainty_distribution(labeled_rows),
        "errors": enrich_errors(errors),
        "warnings": warnings,
        "reproducibility": {
            "deterministic_predictions": True,
            "random_seed_used_for_validation": False,
            "model_is_reused_without_retraining": True,
        },
    }
    write_json(output / "validation_report.json", report)
    write_text(output / "validation_report.txt", validation_report_text(report))
    for stale in ("error_report.json", "error_report.txt"):
        stale_path = output / stale
        if stale_path.exists():
            stale_path.unlink()
    write_csv(
        output / "predictions.csv",
        [
            {
                "record_id": row["record_id"],
                "normalized_smiles": row["normalized_smiles"],
                "prediction": row["prediction"],
                "actual": row["actual"],
                "absolute_error": row["absolute_error"],
                "squared_error": row["squared_error"],
                "uncertainty": row["uncertainty"],
                "high_activity": row["high_activity"],
                "rank": row["rank"],
                "priority_score": row["priority_score"],
            }
            for row in ranking["items"]
        ],
    )
    return report

