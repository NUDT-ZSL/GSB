from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np

from .errors import BusinessError
from .features import FeatureEngine, FeatureResult
from .io_utils import Dataset, Record, combined_fingerprint
from .model import (
    detect_binary_class_balance,
    evaluate_model,
    fit_regression_ensemble,
    predict_with_ensemble,
)
from .normalization import NormalizationResult, StructureNormalizer


SPLIT_ORDER = ("train", "validation", "holdout")


@dataclass
class PreparedRecord:
    record: Record
    normalization: NormalizationResult
    features: FeatureResult | None = None
    duplicate_of: str | None = None
    status: str = "skipped"
    error_codes: list[str] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.status == "ready"


@dataclass
class PreparedDataset:
    dataset: Dataset
    records: list[PreparedRecord]
    summary: dict[str, Any]
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    duplicate_groups: list[dict[str, Any]]


def _normalization_summary(
    role: str,
    total: int,
    prepared: list[NormalizationResult],
) -> dict[str, Any]:
    skipped = [item for item in prepared if not item.ok]
    successes = [item for item in prepared if item.ok]
    error_counts: dict[str, int] = {}
    for item in skipped:
        code = item.error_code or "E_NORMALIZATION_FAILED"
        error_counts[code] = error_counts.get(code, 0) + 1
    transforms = {
        "salt_fragments_removed_rows": sum(
            item.steps.get("fragments_removed", 0) > 0 for item in successes
        ),
        "charge_neutralisation_rows": sum(
            bool(item.steps.get("uncharged")) for item in successes
        ),
        "normalizer_changed_rows": sum(
            bool(item.steps.get("normalized")) for item in successes
        ),
        "tautomer_changed_rows": sum(
            bool(item.steps.get("tautomer_canonicalized")) for item in successes
        ),
        "canonical_smiles_changed_rows": sum(
            item.steps.get("canonical_before") != item.steps.get("canonical_after")
            for item in successes
        ),
        "residual_formal_charge_rows": sum(
            item.formal_charge_after != 0 for item in successes
        ),
    }
    return {
        "role": role,
        "total_read": total,
        "success_count": len(successes),
        "skipped_count": len(skipped),
        "error_counts": error_counts,
        "transforms": transforms,
    }


def prepare_dataset(
    dataset: Dataset,
    normalizer: StructureNormalizer,
    feature_engine: FeatureEngine,
    min_mw: float,
    max_mw: float,
) -> PreparedDataset:
    prepared: list[PreparedRecord] = []
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = list(dataset.warnings)

    for record in dataset.records:
        normalisation = normalizer.normalize(
            record.smiles, record.source_index, record.record_id
        )
        item = PreparedRecord(record=record, normalization=normalisation)
        errors.extend(
            {
                "record_id": record.record_id,
                "source_index": record.source_index,
                "stage": "normalization",
                "error_code": warning_item.get("code", normalisation.error_code),
                "message": warning_item.get("message", normalisation.error_message),
                "recommendation": None,
            }
            for warning_item in normalisation.warnings
            if str(warning_item.get("code", "")).startswith("E_")
        )
        for warning_item in normalisation.warnings:
            warnings.append(
                {
                    **warning_item,
                    "record_id": record.record_id,
                    "source_index": record.source_index,
                    "stage": "normalization",
                }
            )
        if not normalisation.ok:
            item.error_codes.append(
                normalisation.error_code or "E_NORMALIZATION_FAILED"
            )
            errors.append(
                {
                    "record_id": record.record_id,
                    "source_index": record.source_index,
                    "stage": "normalization",
                    "error_code": item.error_codes[-1],
                    "message": normalisation.error_message,
                    "recommendation": None,
                }
            )
            prepared.append(item)
            continue

        feature_result = feature_engine.compute(
            normalisation.normalized_smiles or "",
            record.record_id,
            record.source_index,
            min_mw=min_mw,
            max_mw=max_mw,
        )
        item.features = feature_result
        item.warnings.extend(feature_result.warnings)
        warnings.extend(
            {
                **warning_item,
                "record_id": record.record_id,
                "source_index": record.source_index,
                "stage": "features",
            }
            for warning_item in feature_result.warnings
            if str(warning_item.get("code", "")).startswith("W_")
        )
        if not feature_result.is_valid:
            item.error_codes.extend(feature_result.error_codes)
            for code in feature_result.error_codes:
                matching = [
                    warning_item
                    for warning_item in feature_result.warnings
                    if warning_item.get("code") == code
                ]
                message = (
                    matching[0].get("message")
                    if matching
                    else "候选特征未通过有效性检查。"
                )
                errors.append(
                    {
                        "record_id": record.record_id,
                        "source_index": record.source_index,
                        "stage": "features",
                        "error_code": code,
                        "message": message,
                        "recommendation": None,
                    }
                )
            prepared.append(item)
            continue

        item.status = "ready"
        prepared.append(item)

    duplicate_groups: list[dict[str, Any]] = []
    first_by_smiles: dict[str, PreparedRecord] = {}
    for item in prepared:
        if not item.ready:
            continue
        canonical = item.normalization.normalized_smiles or ""
        if canonical in first_by_smiles:
            item.duplicate_of = first_by_smiles[canonical].record.record_id
        else:
            first_by_smiles[canonical] = item
    for canonical, first in first_by_smiles.items():
        members = [
            item
            for item in prepared
            if item.ready and item.normalization.normalized_smiles == canonical
        ]
        if len(members) > 1:
            duplicate_groups.append(
                {
                    "normalized_smiles": canonical,
                    "record_ids": [item.record.record_id for item in members],
                    "primary_record_id": first.record.record_id,
                    "count": len(members),
                }
            )

    normalisation_results = [item.normalization for item in prepared]
    summary = _normalization_summary(
        dataset.role, len(dataset.records), normalisation_results
    )
    summary.update(
        {
            "feature_valid_count": sum(item.ready for item in prepared),
            "feature_skipped_count": sum(
                item.features is not None and not item.features.is_valid
                for item in prepared
            ),
            "unique_normalized_molecule_count": len(first_by_smiles),
            "duplicate_group_count": len(duplicate_groups),
            "duplicate_record_count": sum(
                len(group["record_ids"]) - 1 for group in duplicate_groups
            ),
            "feature_error_counts": {
                code: sum(
                    code in (item.features.error_codes if item.features else [])
                    for item in prepared
                )
                for code in sorted(
                    {
                        code
                        for item in prepared
                        if item.features is not None
                        for code in item.features.error_codes
                    }
                )
            },
            "all_error_code_counts": {
                code: sum(
                    code
                    in (
                        item.error_codes
                        + (
                            item.features.error_codes if item.features is not None else []
                        )
                    )
                    for item in prepared
                )
                for code in sorted(
                    {
                        code
                        for item in prepared
                        for code in item.error_codes
                        + (
                            item.features.error_codes if item.features is not None else []
                        )
                    }
                )
            },
        }
    )
    return PreparedDataset(
        dataset=dataset,
        records=prepared,
        summary=summary,
        errors=errors,
        warnings=warnings,
        duplicate_groups=duplicate_groups,
    )


def _deterministic_split(
    prepared: PreparedDataset,
) -> dict[str, str]:
    candidates = [item for item in prepared.records if item.ready]
    if not candidates:
        raise BusinessError(
            "E_EMPTY_LABELED_SET",
            "标注集中没有可用训练记录。",
        )
    keyed = []
    for item in candidates:
        digest = hashlib.sha256(
            f"{item.record.record_id}|{item.normalization.normalized_smiles}".encode(
                "utf-8"
            )
        ).hexdigest()
        keyed.append((digest, item.record.record_id))
    keyed.sort()
    n_total = len(keyed)
    n_validation = max(1, int(round(0.15 * n_total)))
    n_holdout = max(1, int(round(0.15 * n_total)))
    n_train = n_total - n_validation - n_holdout
    if n_train < 8 and n_total >= 10:
        n_train = 8
        remainder = n_total - n_train
        n_validation = max(1, remainder // 2)
        n_holdout = remainder - n_validation
    assignments: dict[str, str] = {}
    for index, (_digest, record_id) in enumerate(keyed):
        if index < n_train:
            assignments[record_id] = "train"
        elif index < n_train + n_validation:
            assignments[record_id] = "validation"
        else:
            assignments[record_id] = "holdout"
    return assignments


def assign_splits(prepared: PreparedDataset) -> tuple[dict[str, str], dict[str, Any]]:
    ready = [item for item in prepared.records if item.ready]
    split_column = prepared.dataset.columns.get("split")
    raw_values = [item.record.split_raw for item in ready]
    any_nonempty = any(
        value is not None and str(value).strip() for value in raw_values
    )
    if split_column and any_nonempty:
        invalid = [
            item.record.record_id
            for item in ready
            if item.record.split_raw is not None
            and str(item.record.split_raw).strip()
            and item.record.split is None
        ]
        if invalid:
            raise BusinessError(
                "E_INVALID_SPLIT",
                "split 字段包含无法识别的值。",
                details={
                    "invalid_record_ids": invalid,
                    "allowed_values": ["train", "validation", "holdout"],
                },
            )
        missing = [
            item.record.record_id
            for item in ready
            if item.record.split is None
        ]
        if missing:
            raise BusinessError(
                "E_MISSING_SPLIT",
                "部分标注行缺少 split；为避免静默误划分，拒绝自动混合用户给定划分。",
                details={"missing_record_ids": missing},
            )
        assignments = {
            item.record.record_id: item.record.split or "train"
            for item in ready
        }
        mode = "provided"
    else:
        assignments = _deterministic_split(prepared)
        mode = "deterministic_hash"

    counts = {
        split_name: sum(value == split_name for value in assignments.values())
        for split_name in SPLIT_ORDER
    }
    empty = [split_name for split_name, count in counts.items() if count == 0]
    if empty:
        raise BusinessError(
            "E_EMPTY_SPLIT",
            "训练/验证/留出划分存在空集合。",
            details={"split_counts": counts, "empty_splits": empty},
        )
    return assignments, {
        "mode": mode,
        "counts": counts,
        "seed_used_for_assignment": False,
    }


def build_training_data(
    prepared: PreparedDataset,
    assignments: dict[str, str],
    feature_names: list[str],
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], list[dict[str, Any]], list[dict[str, Any]]]:
    data: dict[str, list[tuple[PreparedRecord, float]]] = {
        split_name: [] for split_name in SPLIT_ORDER
    }
    target_errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for item in prepared.records:
        if not item.ready:
            continue
        target = item.record.target
        if target is None and item.record.active is not None:
            target = 1.0 if item.record.active else 0.0
        if target is None:
            code = (
                "E_INVALID_TARGET"
                if item.record.target_raw not in (None, "")
                else "E_MISSING_TARGET"
            )
            target_errors.append(
                {
                    "record_id": item.record.record_id,
                    "source_index": item.record.source_index,
                    "stage": "target",
                    "error_code": code,
                    "message": "目标活性值缺失或不是有限数值。",
                    "recommendation": None,
                }
            )
            continue
        split_name = assignments[item.record.record_id]
        data[split_name].append((item, float(target)))

    matrices: dict[str, np.ndarray] = {}
    targets: dict[str, np.ndarray] = {}
    metadata: list[dict[str, Any]] = []
    for split_name, rows in data.items():
        if not rows:
            raise BusinessError(
                "E_EMPTY_SPLIT",
                f"{split_name} 划分没有可用目标样本。",
                details={"split": split_name},
            )
        matrix = np.vstack(
            [
                np.asarray(item.features.vector(feature_names), dtype=float)
                for item, _target in rows
            ]
        )
        y = np.asarray([target for _item, target in rows], dtype=float)
        matrices[split_name] = matrix
        targets[split_name] = y
        for item, target in rows:
            metadata.append(
                {
                    "record_id": item.record.record_id,
                    "source_index": item.record.source_index,
                    "normalized_smiles": item.normalization.normalized_smiles,
                    "split": split_name,
                    "target": target,
                }
            )

    split_smiles = {
        split_name: {
            item.normalization.normalized_smiles
            for item, _target in data[split_name]
        }
        for split_name in SPLIT_ORDER
    }
    leakage_pairs = []
    for left_index, left in enumerate(SPLIT_ORDER):
        for right in SPLIT_ORDER[left_index + 1 :]:
            overlap = split_smiles[left] & split_smiles[right]
            if overlap:
                leakage_pairs.append(
                    {
                        "splits": [left, right],
                        "canonical_smiles": sorted(overlap),
                    }
                )
    if leakage_pairs:
        warnings.append(
            {
                "code": "W_SPLIT_STRUCTURE_OVERLAP",
                "message": "规范化后的相同分子横跨多个划分，评估指标可能偏乐观。",
                "pairs": leakage_pairs,
            }
        )
    return matrices, targets, metadata, warnings + target_errors


def train_model_from_prepared(
    prepared: PreparedDataset,
    feature_engine: FeatureEngine,
    target_name: str,
    direction: str,
    ood_z_threshold: float,
    n_members: int,
    ridge_lambda: float,
    random_seed: int,
    min_class_fraction: float,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    assignments, split_metadata = assign_splits(prepared)
    matrices, targets, sample_metadata, data_warnings = build_training_data(
        prepared, assignments, feature_engine.feature_names
    )
    all_targets = np.concatenate([targets[split] for split in SPLIT_ORDER])
    class_balance = detect_binary_class_balance(
        all_targets, min_class_fraction=min_class_fraction
    )
    if class_balance["extreme_imbalance"]:
        raise BusinessError(
            "E_EXTREME_CLASS_IMBALANCE",
            "标注集为二分类标签且少数类比例过低。",
            details={
                "class_balance": class_balance,
                "min_class_fraction": min_class_fraction,
            },
        )

    model = fit_regression_ensemble(
        matrices["train"],
        targets["train"],
        feature_names=feature_engine.feature_names,
        target_name=target_name,
        direction=direction,
        n_members=n_members,
        ridge_lambda=ridge_lambda,
        random_seed=random_seed,
    )
    model["training"] = {
        "split_mode": split_metadata["mode"],
        "split_counts": split_metadata["counts"],
        "split_assignment_seed_used": False,
        "bootstrap_random_seed": random_seed,
        "n_features": len(feature_engine.feature_names),
        "target_name": target_name,
        "target_direction": direction,
    }
    model["class_balance"] = class_balance
    evaluation = evaluate_model(
        model,
        matrices,
        targets,
        ood_z_threshold=ood_z_threshold,
    )
    model["validation_summary"] = evaluation
    training_report = {
        "split": split_metadata,
        "samples": sample_metadata,
        "class_balance": class_balance,
        "warnings": data_warnings,
        "target_name": target_name,
        "target_direction": direction,
    }
    return model, evaluation, training_report, data_warnings


def predict_prepared(
    prepared: PreparedDataset,
    model: dict[str, Any],
    feature_engine: FeatureEngine,
    ood_z_threshold: float,
) -> list[dict[str, Any]]:
    ready = [item for item in prepared.records if item.ready]
    if not ready:
        raise BusinessError(
            "E_NO_VALID_CANDIDATES",
            "候选库中没有通过规范化与特征检查的分子。",
        )
    matrix = np.vstack(
        [
            np.asarray(
                item.features.vector(model["feature_names"]),
                dtype=float,
            )
            for item in ready
        ]
    )
    prediction = predict_with_ensemble(
        matrix, model, ood_z_threshold=ood_z_threshold
    )
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(ready):
        feature_result = item.features
        assert feature_result is not None
        shifted = bool(prediction["distribution_shift"][index])
        high_risk_reasons = []
        if shifted:
            high_risk_reasons.append(
                "特征分布超出训练适用域（z 分数或 novel score 超过阈值）"
            )
        if feature_result.out_of_range_features:
            high_risk_reasons.append(
                "存在越界描述符: "
                + ", ".join(feature_result.out_of_range_features)
            )
        rows.append(
            {
                "record_id": item.record.record_id,
                "source_index": item.record.source_index,
                "original_smiles": item.record.smiles,
                "normalized_smiles": item.normalization.normalized_smiles,
                "prediction": float(prediction["prediction"][index]),
                "model_std": float(prediction["model_std"][index]),
                "residual_std": float(prediction["residual_std"][index]),
                "uncertainty": float(prediction["uncertainty"][index]),
                "prediction_lower_90": float(
                    prediction["prediction"][index] - 1.645 * prediction["uncertainty"][index]
                ),
                "prediction_upper_90": float(
                    prediction["prediction"][index] + 1.645 * prediction["uncertainty"][index]
                ),
                "novelty_score": float(prediction["novelty_score"][index]),
                "max_abs_z": float(prediction["max_abs_z"][index]),
                "distribution_shift": shifted,
                "high_risk": shifted or bool(feature_result.out_of_range_features),
                "high_risk_reasons": high_risk_reasons,
                "missing_features": feature_result.missing_features,
                "out_of_range_features": feature_result.out_of_range_features,
                "duplicate_of": item.duplicate_of,
                "feature_warnings": feature_result.warnings,
            }
        )
    uncertainty_values = np.asarray(
        [row["uncertainty"] for row in rows], dtype=float
    )
    for index, row in enumerate(rows):
        row["uncertainty_percentile"] = float(
            np.mean(uncertainty_values <= uncertainty_values[index])
        )
    return rows


def rank_candidates(
    predictions: list[dict[str, Any]],
    direction: str,
    threshold: float | None,
    top_k: int,
    uncertainty_penalty: float,
    exclude_high_risk: bool,
) -> dict[str, Any]:
    if top_k < 0:
        raise BusinessError("E_TOP_K_INVALID", "入选名额不能为负数。")
    if threshold is not None and not math.isfinite(float(threshold)):
        raise BusinessError("E_THRESHOLD_INVALID", "阈值必须是有限数值。")
    sign = 1.0 if direction == "higher_is_better" else -1.0
    ranked = []
    for row in predictions:
        priority = sign * float(row["prediction"]) - uncertainty_penalty * float(
            row["uncertainty"]
        )
        threshold_pass = (
            True
            if threshold is None
            else sign * float(row["prediction"]) >= sign * float(threshold)
        )
        ranked.append(
            {
                **row,
                "priority_score": float(priority),
                "threshold_pass": bool(threshold_pass),
            }
        )
    ranked.sort(
        key=lambda row: (
            -row["priority_score"],
            bool(row.get("duplicate_of")),
            str(row["record_id"]),
        )
    )

    eligible_rank = 0
    selected: list[dict[str, Any]] = []
    for rank, row in enumerate(ranked, start=1):
        row["rank"] = rank
        row["selection_rank"] = None
        decision_code = None
        decision_text = None
        if row.get("duplicate_of"):
            decision_code = "DUPLICATE_CANONICAL"
            decision_text = (
                f"与 {row['duplicate_of']} 规范化后为同一分子，不重复占用合成名额。"
            )
        elif not row["threshold_pass"]:
            decision_code = "BELOW_THRESHOLD"
            decision_text = (
                f"预测值 {row['prediction']:.4g} 未达到"
                f" {direction} 阈值 {threshold:.4g}。"
            )
        elif exclude_high_risk and row.get("high_risk"):
            decision_code = "HIGH_RISK_EXCLUDED"
            decision_text = "特征分布明显偏离训练集，按高风险排除策略跳过。"
        else:
            eligible_rank += 1
            row["selection_rank"] = eligible_rank
            if eligible_rank <= top_k:
                decision_code = "SELECTED"
                decision_text = (
                    f"通过阈值且按‘预测值 - {uncertainty_penalty:g}×不确定性’"
                    f"排序位于前 {top_k}。"
                )
                selected.append(row)
            else:
                decision_code = "OUTSIDE_TOP_K"
                decision_text = f"综合排序第 {eligible_rank}，超出 {top_k} 个入选名额。"
        row["decision"] = "included" if decision_code == "SELECTED" else "excluded"
        row["decision_code"] = decision_code
        row["decision_reason"] = decision_text
        if row.get("high_risk"):
            row["decision_reason"] += " 高风险标记: " + "；".join(
                row.get("high_risk_reasons", ["特征分布异常"])
            )

    return {
        "direction": direction,
        "threshold_basis": "raw_prediction",
        "uncertainty_penalty": uncertainty_penalty,
        "exclude_high_risk": exclude_high_risk,
        "threshold": threshold,
        "top_k": top_k,
        "items": ranked,
        "selected_ids": [row["record_id"] for row in selected],
        "selected_candidates": selected,
        "selected_count": len(selected),
        "eligible_unique_count": eligible_rank,
    }


def uncertainty_distribution(predictions: list[dict[str, Any]]) -> dict[str, Any]:
    if not predictions:
        return {
            "count": 0,
            "min": None,
            "p25": None,
            "median": None,
            "p75": None,
            "p90": None,
            "max": None,
            "mean": None,
            "high_risk_count": 0,
            "distribution_shift_count": 0,
        }
    values = np.asarray([row["uncertainty"] for row in predictions], dtype=float)
    return {
        "count": int(values.size),
        "min": float(values.min()),
        "p25": float(np.quantile(values, 0.25)),
        "median": float(np.quantile(values, 0.5)),
        "p75": float(np.quantile(values, 0.75)),
        "p90": float(np.quantile(values, 0.90)),
        "max": float(values.max()),
        "mean": float(values.mean()),
        "high_risk_count": int(sum(bool(row["high_risk"]) for row in predictions)),
        "distribution_shift_count": int(
            sum(bool(row["distribution_shift"]) for row in predictions)
        ),
    }


def split_predictions_by_stage(
    predictions: list[dict[str, Any]], ranking: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    selected_ids = {
        row["record_id"] for row in ranking.get("selected_candidates", [])
    }
    selected = [
        row for row in predictions if row["record_id"] in selected_ids
    ]
    excluded = [
        row for row in predictions if row["record_id"] not in selected_ids
    ]
    return selected, excluded


def run_data_fingerprint(
    datasets: list[Dataset],
    config: dict[str, Any],
) -> tuple[str, list[dict[str, Any]]]:
    inputs = [dataset.to_metadata() for dataset in datasets]
    digest = combined_fingerprint(
        [
            *[
                {"role": dataset.role, "sha256": dataset.sha256}
                for dataset in datasets
            ],
            {"configuration": config},
        ]
    )
    return digest, inputs


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

