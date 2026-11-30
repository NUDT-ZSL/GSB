from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import rdkit

from . import __version__
from .errors import BusinessError
from .features import FeatureEngine
from .io_utils import (
    combined_fingerprint,
    read_dataset,
    write_csv,
    write_json,
    write_text,
)
from .model import (
    DEFAULT_ENSEMBLE_SIZE,
    DEFAULT_RANDOM_SEED,
    DEFAULT_RIDGE_LAMBDA,
    save_model,
)
from .normalization import StructureNormalizer
from .reports import enrich_errors, screen_report_text
from .screening import (
    predict_prepared,
    prepare_dataset,
    rank_candidates,
    train_model_from_prepared,
    uncertainty_distribution,
    utc_now,
)


def _validate_arguments(
    direction: str,
    threshold: float | None,
    top_k: int,
    uncertainty_penalty: float,
    ood_z_threshold: float,
    min_mw: float,
    max_mw: float,
    n_members: int,
    ridge_lambda: float,
    min_class_fraction: float,
) -> None:
    if direction not in {"higher_is_better", "lower_is_better"}:
        raise BusinessError("E_THRESHOLD_INVALID", "目标方向必须是 higher_is_better 或 lower_is_better。")
    if threshold is not None and not math.isfinite(float(threshold)):
        raise BusinessError("E_THRESHOLD_INVALID", "阈值必须是有限数值。")
    if top_k < 0:
        raise BusinessError("E_TOP_K_INVALID", "入选名额必须是非负整数。")
    for label, value in (
        ("uncertainty_penalty", uncertainty_penalty),
        ("ood_z_threshold", ood_z_threshold),
        ("min_mw", min_mw),
        ("max_mw", max_mw),
        ("ridge_lambda", ridge_lambda),
        ("min_class_fraction", min_class_fraction),
    ):
        if not math.isfinite(float(value)):
            raise BusinessError("E_THRESHOLD_INVALID", f"{label} 必须是有限数值。")
    if min_mw <= 0 or max_mw <= min_mw:
        raise BusinessError(
            "E_MOLECULAR_WEIGHT_OUT_OF_RANGE",
            "分子量合理区间无效。",
            details={"min_mw": min_mw, "max_mw": max_mw},
        )
    if uncertainty_penalty < 0:
        raise BusinessError("E_THRESHOLD_INVALID", "不确定性惩罚系数不能为负。")
    if ood_z_threshold <= 0:
        raise BusinessError("E_THRESHOLD_INVALID", "OOD z 阈值必须大于 0。")
    if ridge_lambda <= 0:
        raise BusinessError("E_THRESHOLD_INVALID", "岭回归正则系数必须大于 0。")
    if n_members < 2:
        raise BusinessError("E_THRESHOLD_INVALID", "集成成员数至少为 2。")
    if not (0.0 <= min_class_fraction <= 0.5):
        raise BusinessError("E_THRESHOLD_INVALID", "最小少数类比例必须在 [0, 0.5] 内。")


def _raise_no_valid_candidates(prepared: Any) -> None:
    codes = {
        code
        for item in prepared.records
        for code in item.error_codes
    }
    if codes == {"E_MOLECULAR_WEIGHT_OUT_OF_RANGE"}:
        raise BusinessError(
            "E_MOLECULAR_WEIGHT_OUT_OF_RANGE",
            "所有候选的分子量均超出允许范围。",
            details={"row_errors": enrich_errors(prepared.errors)},
        )
    if codes == {"E_NONFINITE_FEATURE"}:
        raise BusinessError(
            "E_NONFINITE_FEATURE",
            "所有候选的特征均含 NaN/无穷值。",
            details={"row_errors": enrich_errors(prepared.errors)},
        )
    raise BusinessError(
        "E_NO_VALID_CANDIDATES",
        "候选库中没有通过规范化与特征边界检查的分子。",
        details={"row_errors": enrich_errors(prepared.errors)},
    )


def _recommendations(
    candidate_prepared: Any,
    predictions: list[dict[str, Any]],
    evaluation: dict[str, Any],
    duplicates: list[dict[str, Any]],
) -> list[str]:
    recommendations: list[str] = []
    row_errors = [error for error in candidate_prepared.errors if error.get("error_code")]
    if row_errors:
        recommendations.append(
            f"有 {len(row_errors)} 条候选记录因结构/特征错误被跳过；先按规范化日志修复，再重新预测。"
        )
    high_risk_count = sum(bool(row["high_risk"]) for row in predictions)
    if high_risk_count:
        recommendations.append(
            f"有 {high_risk_count} 个候选超出训练适用域；合成前应人工复核或补充相似训练样本。"
        )
    if duplicates:
        recommendations.append(
            f"发现 {len(duplicates)} 组规范化重复结构；排序已避免重复占用合成名额。"
        )
    holdout_r2 = evaluation.get("holdout", {}).get("r2")
    if holdout_r2 is not None and holdout_r2 < 0.30:
        recommendations.append(
            "留出集 R² 低于 0.30，模型泛化能力有限；建议扩大标注集或检查目标标签质量。"
        )
    return recommendations


def run_screen(
    candidates_path: str | Path,
    labels_path: str | Path,
    output_dir: str | Path,
    threshold: float | None = None,
    top_k: int = 10,
    direction: str = "higher_is_better",
    uncertainty_penalty: float = 1.0,
    exclude_high_risk: bool = False,
    ood_z_threshold: float = 3.0,
    min_mw: float = 10.0,
    max_mw: float = 2000.0,
    choose_tautomer: bool = True,
    target_name: str = "target_property",
    n_members: int = DEFAULT_ENSEMBLE_SIZE,
    ridge_lambda: float = DEFAULT_RIDGE_LAMBDA,
    random_seed: int = DEFAULT_RANDOM_SEED,
    min_class_fraction: float = 0.10,
) -> dict[str, Any]:
    _validate_arguments(
        direction,
        threshold,
        top_k,
        uncertainty_penalty,
        ood_z_threshold,
        min_mw,
        max_mw,
        n_members,
        ridge_lambda,
        min_class_fraction,
    )
    candidate_dataset = read_dataset(candidates_path, role="candidates", require_smiles=True)
    if not candidate_dataset.records:
        raise BusinessError(
            "E_EMPTY_CANDIDATE_LIBRARY",
            "候选库为空。",
            details={"path": str(candidate_dataset.path)},
        )
    label_dataset = read_dataset(labels_path, role="labeled", require_smiles=True)
    if not label_dataset.records:
        raise BusinessError(
            "E_EMPTY_LABELED_SET",
            "标注集为空。",
            details={"path": str(label_dataset.path)},
        )

    configuration = {
        "threshold": threshold,
        "top_k": top_k,
        "target_direction": direction,
        "uncertainty_penalty": uncertainty_penalty,
        "exclude_high_risk": exclude_high_risk,
        "ood_z_threshold": ood_z_threshold,
        "molecular_weight_bounds": [min_mw, max_mw],
        "tautomer_canonicalisation": choose_tautomer,
        "target_name": target_name,
        "ensemble_members": n_members,
        "ridge_lambda": ridge_lambda,
        "bootstrap_seed": random_seed,
        "min_class_fraction": min_class_fraction,
    }
    normalizer = StructureNormalizer(choose_tautomer=choose_tautomer)
    feature_engine = FeatureEngine()
    candidate_prepared = prepare_dataset(
        candidate_dataset, normalizer, feature_engine, min_mw, max_mw
    )
    if not any(item.ready for item in candidate_prepared.records):
        _raise_no_valid_candidates(candidate_prepared)
    label_prepared = prepare_dataset(
        label_dataset, normalizer, feature_engine, min_mw, max_mw
    )
    if not any(item.ready for item in label_prepared.records):
        raise BusinessError(
            "E_EMPTY_LABELED_SET",
            "标注集没有通过规范化与特征检查的有效行。",
            details={"row_errors": enrich_errors(label_prepared.errors)},
        )

    model, evaluation, training_report, training_warnings = train_model_from_prepared(
        label_prepared,
        feature_engine,
        target_name=target_name,
        direction=direction,
        ood_z_threshold=ood_z_threshold,
        n_members=n_members,
        ridge_lambda=ridge_lambda,
        random_seed=random_seed,
        min_class_fraction=min_class_fraction,
    )
    predictions = predict_prepared(
        candidate_prepared,
        model,
        feature_engine,
        ood_z_threshold=ood_z_threshold,
    )
    ranking = rank_candidates(
        predictions,
        direction=direction,
        threshold=threshold,
        top_k=top_k,
        uncertainty_penalty=uncertainty_penalty,
        exclude_high_risk=exclude_high_risk,
    )

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    model_path = output / "model.json"
    model["created_at"] = utc_now()
    model["pipeline_version"] = __version__
    model_sha256 = save_model(model_path, model)
    data_fingerprint = combined_fingerprint(
        [
            {"role": "candidates", "sha256": candidate_dataset.sha256},
            {"role": "labeled", "sha256": label_dataset.sha256},
            {"configuration": configuration},
        ]
    )
    run_id = "screen-" + data_fingerprint[:12]

    training_errors = [
        item
        for item in training_warnings
        if str(item.get("code", "")).startswith("E_")
    ]
    training_warnings_only = [
        item
        for item in training_warnings
        if not str(item.get("code", "")).startswith("E_")
    ]
    all_errors = enrich_errors(
        candidate_prepared.errors + label_prepared.errors + training_errors
    )
    all_warnings = (
        candidate_prepared.warnings
        + label_prepared.warnings
        + training_warnings_only
    )
    uncertainty = uncertainty_distribution(predictions)
    recommendations = _recommendations(
        candidate_prepared, predictions, evaluation, candidate_prepared.duplicate_groups
    )

    model_summary = {
        "path": str(model_path),
        "sha256": model_sha256,
        "target_name": target_name,
        "target_direction": direction,
        "feature_names": feature_engine.feature_names,
        "feature_scaler": model["feature_scaler"],
        "ensemble": {
            "method": model["ensemble"]["method"],
            "n_members": model["ensemble"]["n_members"],
            "ridge_lambda": model["ensemble"]["ridge_lambda"],
            "oob_residual_std": model["ensemble"]["oob_residual_std"],
            "train_rmse": model["ensemble"]["train_rmse"],
            "bootstrap_random_seed": model["ensemble"]["random_seed"],
        },
        "training": model["training"],
        "class_balance": model["class_balance"],
    }
    report = {
        "schema_version": "1.0",
        "report_type": "screening_run",
        "status": "success",
        "run_id": run_id,
        "generated_at": utc_now(),
        "pipeline_version": __version__,
        "data_fingerprint": data_fingerprint,
        "input_fingerprints": [
            candidate_dataset.to_metadata(),
            label_dataset.to_metadata(),
        ],
        "environment": {
            "python": __import__("sys").version.split()[0],
            "numpy": np.__version__,
            "rdkit": rdkit.__version__,
        },
        "configuration": configuration,
        "normalization": {
            "candidate_library": candidate_prepared.summary,
            "labeled_set": label_prepared.summary,
            "candidate_duplicate_groups": candidate_prepared.duplicate_groups,
            "labeled_duplicate_groups": label_prepared.duplicate_groups,
        },
        "feature_schema": {
            "required_descriptors": feature_engine.required_features,
            "descriptor_count": len(feature_engine.feature_names) - 64,
            "graph_encoding": "hashed_morgan_fingerprint_radius_2_64_bits",
            "graph_bit_count": 64,
            "n_features": len(feature_engine.feature_names),
            "feature_names": feature_engine.feature_names,
        },
        "model": model_summary,
        "model_evaluation": evaluation,
        "training_data": training_report,
        "candidate_predictions": {
            "total_input": len(candidate_dataset.records),
            "predicted_count": len(predictions),
            "skipped_count": len(candidate_dataset.records) - len(predictions),
            "uncertainty_method": "ensemble_std_plus_oob_residual_std",
            "high_risk_count": uncertainty["high_risk_count"],
            "distribution_shift_count": uncertainty["distribution_shift_count"],
            "uncertainty_distribution": uncertainty,
        },
        "ranking": ranking,
        "quality_checks": {
            "candidate_empty": False,
            "candidate_duplicate_groups": len(candidate_prepared.duplicate_groups),
            "feature_nonfinite_count": sum(
                bool(item.features and item.features.missing_features)
                for item in candidate_prepared.records
            ),
            "feature_out_of_range_count": sum(
                bool(item.features and item.features.out_of_range_features)
                for item in candidate_prepared.records
            ),
            "class_balance": model["class_balance"],
            "split_warnings": training_warnings_only,
        },
        "errors": all_errors,
        "warnings": all_warnings,
        "recommendations": recommendations,
    }
    write_json(output / "report.json", report)
    write_text(output / "report.txt", screen_report_text(report))
    for stale in ("error_report.json", "error_report.txt"):
        stale_path = output / stale
        if stale_path.exists():
            stale_path.unlink()

    normalisation_rows = []
    for role, prepared in (
        ("candidates", candidate_prepared),
        ("labeled", label_prepared),
    ):
        for item in prepared.records:
            normalisation_rows.append(
                {
                    "role": role,
                    "source_index": item.record.source_index,
                    "record_id": item.record.record_id,
                    "original_smiles": item.normalization.original_smiles,
                    "normalized_smiles": item.normalization.normalized_smiles,
                    "status": item.normalization.status,
                    "error_code": item.normalization.error_code,
                    "error_message": item.normalization.error_message,
                    "warnings": item.normalization.warnings,
                    "steps": item.normalization.steps,
                    "heavy_atom_count": item.normalization.heavy_atom_count,
                    "formal_charge_after": item.normalization.formal_charge_after,
                    "feature_status": (
                        "not_computed"
                        if item.features is None
                        else ("valid" if item.features.is_valid else "invalid")
                    ),
                    "feature_error_codes": (
                        [] if item.features is None else item.features.error_codes
                    ),
                }
            )
    write_csv(output / "normalization_log.csv", normalisation_rows)
    write_json(output / "normalization_log.json", normalisation_rows)

    feature_rows = []
    for item in candidate_prepared.records:
        if item.features is not None:
            row = item.features.to_row()
            row["duplicate_of"] = item.duplicate_of
            feature_rows.append(row)
    feature_fieldnames = [
        "record_id",
        "source_index",
        "normalized_smiles",
        *feature_engine.feature_names,
        "missing_features",
        "out_of_range_features",
        "error_codes",
        "warnings",
        "is_valid",
        "duplicate_of",
    ]
    write_csv(output / "features.csv", feature_rows, feature_fieldnames)

    prediction_fieldnames = [
        "record_id",
        "source_index",
        "original_smiles",
        "normalized_smiles",
        "prediction",
        "model_std",
        "residual_std",
        "uncertainty",
        "prediction_lower_90",
        "prediction_upper_90",
        "novelty_score",
        "max_abs_z",
        "distribution_shift",
        "high_risk",
        "high_risk_reasons",
        "missing_features",
        "out_of_range_features",
        "duplicate_of",
        "uncertainty_percentile",
    ]
    write_csv(output / "predictions.csv", predictions, prediction_fieldnames)
    ranking_fieldnames = [
        "rank",
        "selection_rank",
        "record_id",
        "normalized_smiles",
        "prediction",
        "uncertainty",
        "priority_score",
        "threshold_pass",
        "high_risk",
        "duplicate_of",
        "decision",
        "decision_code",
        "decision_reason",
    ]
    write_csv(output / "ranking.csv", ranking["items"], ranking_fieldnames)

    return {
        "report": report,
        "report_path": str(output / "report.json"),
        "model_path": str(model_path),
        "output_dir": str(output),
    }


def run_demo(
    data_dir: str | Path,
    output_dir: str | Path,
    threshold: float | None = None,
    top_k: int = 10,
    direction: str = "higher_is_better",
    target_name: str = "activity_pIC50",
    validation_top_k: int = 5,
    activity_threshold: float | None = None,
) -> dict[str, Any]:
    from .validation import run_validation

    data_dir = Path(data_dir)
    screen_output = Path(output_dir) / "screen"
    validation_output = Path(output_dir) / "validation"
    screen_result = run_screen(
        data_dir / "candidate_library.csv",
        data_dir / "labeled_set.csv",
        screen_output,
        threshold=threshold,
        top_k=top_k,
        direction=direction,
        target_name=target_name,
    )
    validation_report = run_validation(
        screen_result["model_path"],
        data_dir / "validation_library.csv",
        validation_output,
        top_k=validation_top_k,
        activity_threshold=activity_threshold,
        ood_z_threshold=3.0,
    )
    return {
        "screen": screen_result["report"],
        "validation": validation_report,
        "screen_output": str(screen_output),
        "validation_output": str(validation_output),
    }

