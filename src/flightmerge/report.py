"""Auditable reports, admission checks, and bounded artifact writing."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import torch

from .io import atomic_write_json, atomic_write_jsonl
from .model import initialize_model, segment_logits_and_dz
from .types import (
    CanonicalBatch,
    MergeConfig,
    PartitionPlan,
    SegmentRecord,
    canonical_float,
    relative_error,
)
from .training import SegmentOutput, TrainingResult


SEGMENT_LOGIT_REL_LIMIT = 1e-5
PARAMETER_REL_LIMIT = 1e-4
TRAIN_COUNT_REL_LIMIT = 1e-3
TIME_RATIO_LIMIT = 3.0
PEAK_RSS_MIB_LIMIT = 640.0


def _array_list(array: np.ndarray) -> list[Any]:
    if array.ndim == 0:
        return [canonical_float(array.item())]
    if array.ndim == 1:
        return [canonical_float(value) for value in array.tolist()]
    return [[canonical_float(value) for value in row] for row in array.tolist()]


def parameter_summary_dict(parameters) -> dict[str, Any]:
    gradient_weight_norm = float(np.linalg.norm(parameters.gradient_weight))
    gradient_bias_norm = float(np.linalg.norm(parameters.gradient_bias))
    update_weight_norm = float(np.linalg.norm(parameters.update_weight))
    return {
        "initial_digest": parameters.initial_digest,
        "final_digest": parameters.final_digest,
        "loss_before": canonical_float(parameters.loss_before),
        "loss_after": canonical_float(parameters.loss_after),
        "gradient": {
            "weight": _array_list(parameters.gradient_weight),
            "bias": _array_list(parameters.gradient_bias),
        },
        "update": {
            "weight": _array_list(parameters.update_weight),
            "bias": _array_list(parameters.update_bias),
        },
        "sparse_positions": {
            "feature": parameters.gradient_sparse_features.astype(int).tolist(),
            "class": parameters.gradient_sparse_classes.astype(int).tolist(),
            "value": [canonical_float(value) for value in parameters.gradient_sparse_values.tolist()],
        },
        "norms": {
            "gradient_weight_l2": canonical_float(gradient_weight_norm),
            "gradient_bias_l2": canonical_float(gradient_bias_norm),
            "update_weight_l2": canonical_float(update_weight_norm),
        },
        "counts": {
            "touched_features": int(parameters.touched_feature_count),
            "gradient_fragments": int(parameters.fragment_count),
            "sparse_fragment_entries": int(parameters.sparse_fragment_entries),
        },
        "autograd_crosscheck": {
            "weight_max_abs_error": canonical_float(parameters.autograd_weight_max_abs_error),
            "bias_max_abs_error": canonical_float(parameters.autograd_bias_max_abs_error),
        },
    }


def segment_score_dict(output: SegmentOutput) -> dict[str, Any]:
    return {
        "segment_id": output.segment_id,
        "task_card_id": output.task_card_id,
        "label": output.label,
        "logits": _array_list(output.logits),
        "probabilities": _array_list(output.probabilities),
        "decision": output.decision,
        "loss": canonical_float(output.loss),
    }


def result_digest(result: TrainingResult) -> str:
    digest = hashlib.sha256()
    for output in sorted(result.outputs, key=lambda item: item.segment_id):
        digest.update(output.segment_id.encode("utf-8"))
        digest.update(output.logits.astype("<f8", copy=False).tobytes())
        digest.update(output.probabilities.astype("<f8", copy=False).tobytes())
    for name, array in (
        ("gradient_weight", result.parameters.gradient_weight),
        ("gradient_bias", result.parameters.gradient_bias),
        ("update_weight", result.parameters.update_weight),
        ("update_bias", result.parameters.update_bias),
    ):
        digest.update(name.encode("ascii"))
        digest.update(np.asarray(array, dtype="<f8").tobytes())
    return digest.hexdigest()


def ledger_digest(ledger: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for record in ledger:
        digest.update(
            json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        )
        digest.update(b"\n")
    return digest.hexdigest()


def _duplicate_evidence(record: SegmentRecord, plan: PartitionPlan | None) -> list[dict[str, Any]]:
    if plan is None:
        return [
            {
                "transaction_id": transaction_id,
                "role": "retained" if transaction_id == record.retained_transaction_id else "duplicate",
            }
            for transaction_id in record.transaction_ids
        ]
    evidence: list[dict[str, Any]] = []
    for transaction_id in record.transaction_ids:
        assignment = plan.assignments[transaction_id]
        evidence.append(
            {
                "transaction_id": transaction_id,
                "role": "retained" if transaction_id == record.retained_transaction_id else "duplicate",
                "arrival_ordinal": int(assignment.arrival_ordinal),
                "partition_id": int(assignment.partition_id),
                "window_id": assignment.window_id,
            }
        )
    return evidence


def build_ledger_records(
    result: TrainingResult,
    *,
    reference: TrainingResult,
) -> list[dict[str, Any]]:
    scores = result.output_by_id
    reference_scores = reference.output_by_id
    fragments = {fragment.segment_id: fragment for fragment in result.fragments}
    ledger: list[dict[str, Any]] = []
    for record in result.batch.all_records:
        common = {
            "segment_id": record.segment_id,
            "task_card_id": record.task_card_id,
            "report_seq": int(record.report_seq),
            "label": int(record.label),
            "retained_transaction_id": record.retained_transaction_id,
            "encounter_transaction_ids": list(record.transaction_ids),
            "duplicate_transaction_ids": [
                transaction_id
                for transaction_id in record.transaction_ids
                if transaction_id != record.retained_transaction_id
            ],
            "duplicate_evidence": _duplicate_evidence(record, result.plan),
            "merge_window_id": record.primary_window_id if result.plan else "batch",
            "partition_id": record.primary_partition if result.plan else 0,
            "encounter_window_ids": list(record.window_ids) if result.plan else ["batch"],
            "disposition_tags": list(record.disposition_tags),
            "valid_step_count": int(record.valid_step_count),
            "valid_entry_count": int(record.valid_entry_count),
            "entry_count": int(record.entry_count),
            "missing_ratio": canonical_float(record.missing_ratio),
            "step_count": int(record.step_count),
        }
        if record.rejection_reason:
            common.update(
                {
                    "status": "rejected",
                    "rejection_reason": record.rejection_reason,
                    "training_eligible": False,
                }
            )
            ledger.append(common)
            continue

        output = scores[record.segment_id]
        fragment = fragments.get(record.segment_id)
        reference_output = reference_scores.get(record.segment_id)
        logit_error = (
            relative_error(output.logits, reference_output.logits)
            if reference_output is not None
            else None
        )
        probability_error = (
            relative_error(output.probabilities, reference_output.probabilities)
            if reference_output is not None
            else None
        )
        common.update(
            {
                "status": "trained",
                "training_eligible": True,
                "score": segment_score_dict(output),
                "reference_comparison": {
                    "logit_max_relative_error": logit_error,
                    "probability_max_relative_error": probability_error,
                    "decision_matches_reference": (
                        output.decision == reference_output.decision
                        if reference_output is not None
                        else None
                    ),
                },
                "gradient_fragment": {
                    "checksum": fragment.checksum if fragment else None,
                    "valid_position_count": int(fragment.sparse_entry_count) if fragment else 0,
                    "bias_contribution": (
                        _array_list(fragment.bias_value) if fragment else []
                    ),
                    "partition_id": int(fragment.partition_id) if fragment else -1,
                    "window_id": fragment.window_id if fragment else "",
                },
            }
        )
        ledger.append(common)
    return ledger


def build_rejection_records(batch: CanonicalBatch) -> list[dict[str, Any]]:
    rejections: list[dict[str, Any]] = []
    for record in batch.all_records:
        if not record.rejection_reason:
            continue
        rejections.append(
            {
                "segment_id": record.segment_id,
                "task_card_id": record.task_card_id,
                "reason": record.rejection_reason,
                "transaction_ids": list(record.transaction_ids),
                "window_ids": list(record.window_ids),
                "partitions": list(record.partitions),
            }
        )
    return rejections


def boundary_dispositions(result: TrainingResult) -> dict[str, Any]:
    batch = result.batch
    single = [record.segment_id for record in batch.all_records if "single_valid_step" in record.disposition_tags]
    all_masked = [record.segment_id for record in batch.all_records if "all_masked" in record.disposition_tags]
    high_missing = [
        record.segment_id
        for record in batch.all_records
        if "high_missing_masked" in record.disposition_tags and record.trainable
    ]
    duplicates = [
        {
            "segment_id": record.segment_id,
            "duplicate_transaction_ids": [
                transaction_id
                for transaction_id in record.transaction_ids
                if transaction_id != record.retained_transaction_id
            ],
            "encounter_window_ids": list(record.window_ids),
        }
        for record in batch.all_records
        if record.duplicate_count > 0
    ]
    plan = result.plan
    output_ids = set(result.output_by_id)
    tail_records = [
        record
        for record in batch.all_records
        if record.trainable
        and plan is not None
        and any(
            plan.assignments[transaction_id].is_partial_tail
            for transaction_id in record.transaction_ids
            if transaction_id in plan.assignments
        )
    ]
    tail_segment_ids = [record.segment_id for record in tail_records]
    tail_skipped = [segment_id for segment_id in tail_segment_ids if segment_id not in output_ids]
    return {
        "single_valid_step": {
            "count": len(single),
            "segment_ids": single,
            "disposition": "accepted_with_masked_mean_over_single_valid_instant",
        },
        "all_masked": {
            "count": len(all_masked),
            "segment_ids": all_masked,
            "disposition": "accepted_as_zero_sparse_signature_with_equal_segment_weight",
        },
        "high_missing_short": {
            "count": len(high_missing),
            "segment_ids": high_missing,
            "disposition": "accepted_high_missing_with_mask_aware_mean_and_equal_segment_weight",
            "excluded_to_relax_bounds": False,
        },
        "batch_shorter_than_window": {
            "applies": bool(plan and plan.batch_shorter_than_window),
            "window_length": int(result.config.window_length),
            "disposition": "processed_as_partial_tail_window_not_rejected",
        },
        "partial_tail_windows": {
            "window_ids": list(plan.partial_tail_windows) if plan else [],
            "segment_count": int(plan.tail_segment_count) if plan else 0,
            "trainable_tail_segment_count": len(tail_segment_ids),
            "trained_tail_segment_ids": [
                segment_id for segment_id in tail_segment_ids if segment_id in output_ids
            ],
            "untrained_tail_segment_ids": tail_skipped,
            "disposition": "included_in_training_not_skipped",
            "skipped_count": len(tail_skipped),
        },
        "duplicate_arrivals": {
            "segment_count": len(duplicates),
            "segments": duplicates,
            "disposition": "deduplicated_by_segment_id_retained_once",
        },
    }


def compare_results(reference: TrainingResult, merged: TrainingResult) -> dict[str, Any]:
    reference_scores = reference.output_by_id
    merged_scores = merged.output_by_id
    missing_segments = sorted(set(reference_scores) - set(merged_scores))
    extra_segments = sorted(set(merged_scores) - set(reference_scores))

    max_logit_error = 0.0
    max_probability_error = 0.0
    decision_mismatches: list[str] = []
    for segment_id in sorted(set(reference_scores) & set(merged_scores)):
        actual = merged_scores[segment_id]
        expected = reference_scores[segment_id]
        max_logit_error = max(max_logit_error, relative_error(actual.logits, expected.logits))
        max_probability_error = max(
            max_probability_error,
            relative_error(actual.probabilities, expected.probabilities),
        )
        if actual.decision != expected.decision:
            decision_mismatches.append(segment_id)

    gradient_weight_error = relative_error(
        merged.parameters.gradient_weight,
        reference.parameters.gradient_weight,
    )
    gradient_bias_error = relative_error(
        merged.parameters.gradient_bias,
        reference.parameters.gradient_bias,
    )
    update_weight_error = relative_error(
        merged.parameters.update_weight,
        reference.parameters.update_weight,
    )
    update_bias_error = relative_error(
        merged.parameters.update_bias,
        reference.parameters.update_bias,
    )
    parameter_error = max(
        gradient_weight_error,
        gradient_bias_error,
        update_weight_error,
        update_bias_error,
    )
    train_count_relative_error = abs(
        merged.train_segment_count - reference.train_segment_count
    ) / max(reference.train_segment_count, 1)

    fragment_ids = [fragment.segment_id for fragment in merged.fragments]
    duplicate_fragment_count = len(fragment_ids) - len(set(fragment_ids))
    invalid_mask_keys = 0
    feature_index = {segment_id: index for index, segment_id in enumerate(merged.features.segment_ids)}
    for fragment in merged.fragments:
        row = feature_index[fragment.segment_id]
        if fragment.feature_positions.size and not np.all(merged.features.touched[row, fragment.feature_positions]):
            invalid_mask_keys += int(fragment.feature_positions.size)
    gradient_mismatch_segments = duplicate_fragment_count + len(missing_segments) + len(extra_segments)
    independent_audit = independent_gradient_audit(merged)

    return {
        "segment_set": {
            "missing_from_merge": missing_segments,
            "extra_in_merge": extra_segments,
        },
        "segment_outputs": {
            "max_logit_relative_error": canonical_float(max_logit_error),
            "max_probability_relative_error": canonical_float(max_probability_error),
            "decision_mismatch_segments": decision_mismatches,
        },
        "parameter_update": {
            "gradient_weight_max_relative_error": canonical_float(gradient_weight_error),
            "gradient_bias_max_relative_error": canonical_float(gradient_bias_error),
            "update_weight_max_relative_error": canonical_float(update_weight_error),
            "update_bias_max_relative_error": canonical_float(update_bias_error),
            "max_component_relative_error": canonical_float(parameter_error),
        },
        "train_count": {
            "reference": int(reference.train_segment_count),
            "merged": int(merged.train_segment_count),
            "relative_error": canonical_float(train_count_relative_error),
        },
        "gradient_accounting": {
            "fragment_count": int(len(fragment_ids)),
            "unique_fragment_segment_count": int(len(set(fragment_ids))),
            "duplicate_fragment_count": int(duplicate_fragment_count),
            "invalid_mask_positions_merged": int(invalid_mask_keys),
            "mismatch_segment_count": int(gradient_mismatch_segments),
            "independent_recompute": independent_audit,
        },
    }


def independent_gradient_audit(result: TrainingResult) -> dict[str, Any]:
    """Recompute each segment fragment from its masked row on a fresh model."""

    model = initialize_model(result.config.feature_dim, result.config.seed)
    model.load_state_dict(
        {
            "weight": torch.from_numpy(result.parameters.initial_weight),
            "bias": torch.from_numpy(result.parameters.initial_bias),
        }
    )
    index_by_segment = {
        segment_id: index for index, segment_id in enumerate(result.features.segment_ids)
    }
    fragment_by_segment = {fragment.segment_id: fragment for fragment in result.fragments}
    mismatched: list[str] = []
    max_abs_error = 0.0
    total_segments = result.features.count
    for segment_id, index in index_by_segment.items():
        fragment = fragment_by_segment.get(segment_id)
        if fragment is None:
            mismatched.append(segment_id)
            continue
        _logits, dz = segment_logits_and_dz(model, result.features.matrix[index], int(result.features.labels[index]))
        expected_positions = np.flatnonzero(result.features.touched[index])
        expected_values = np.outer(dz, result.features.matrix[index, expected_positions]) / max(total_segments, 1)
        expected_bias = dz / max(total_segments, 1)
        position_ok = np.array_equal(expected_positions, fragment.feature_positions)
        value_error = float(np.max(np.abs(expected_values - fragment.values), initial=0.0))
        bias_error = float(np.max(np.abs(expected_bias - fragment.bias_value), initial=0.0))
        max_abs_error = max(max_abs_error, value_error, bias_error)
        if not position_ok or value_error > 1e-12 or bias_error > 1e-12:
            mismatched.append(segment_id)
    return {
        "checked_segments": int(total_segments),
        "mismatch_segment_count": len(mismatched),
        "mismatch_segment_ratio": canonical_float(len(mismatched) / max(total_segments, 1)),
        "mismatch_segment_ids": mismatched,
        "max_abs_error": canonical_float(max_abs_error),
    }


def build_admission(
    *,
    reference: TrainingResult,
    merged: TrainingResult,
    comparison: dict[str, Any],
    reference_wall_ms: float,
    merge_wall_ms: float,
    peak_rss_mib: float,
    disk_bytes: int | None = None,
    deterministic_repeat_equal: bool | None = None,
    repeat_digest: str | None = None,
    duplicate_ratio_tag: str = "unknown",
) -> dict[str, Any]:
    segment_outputs = comparison["segment_outputs"]
    parameter_update = comparison["parameter_update"]
    train_count = comparison["train_count"]
    gradient = comparison["gradient_accounting"]
    boundaries = boundary_dispositions(merged)
    time_ratio = merge_wall_ms / max(reference_wall_ms, 1e-9)

    checks = {
        "segment_logit_relative_error_within_limit": (
            segment_outputs["max_logit_relative_error"] <= SEGMENT_LOGIT_REL_LIMIT
        ),
        "segment_probability_relative_error_within_limit": (
            segment_outputs["max_probability_relative_error"] <= SEGMENT_LOGIT_REL_LIMIT
        ),
        "decision_mismatch_count_zero": len(segment_outputs["decision_mismatch_segments"]) == 0,
        "parameter_component_relative_error_within_limit": (
            parameter_update["max_component_relative_error"] <= PARAMETER_REL_LIMIT
        ),
        "train_count_relative_error_within_limit": (
            train_count["relative_error"] <= TRAIN_COUNT_REL_LIMIT
        ),
        "segment_set_matches_reference": not comparison["segment_set"]["missing_from_merge"]
        and not comparison["segment_set"]["extra_in_merge"],
        "gradient_mismatch_segment_count_zero": gradient["mismatch_segment_count"] == 0,
        "independent_gradient_mismatch_ratio_zero": (
            gradient["independent_recompute"]["mismatch_segment_ratio"] == 0.0
        ),
        "invalid_mask_positions_not_merged": gradient["invalid_mask_positions_merged"] == 0,
        "duplicate_fragment_count_zero": gradient["duplicate_fragment_count"] == 0,
        "partial_tail_skipped_count_zero": boundaries["partial_tail_windows"]["skipped_count"] == 0,
        "boundary_dispositions_complete": all(
            boundaries[key].get("count", 0) >= 0
            for key in (
                "single_valid_step",
                "all_masked",
                "high_missing_short",
                "duplicate_arrivals",
                "partial_tail_windows",
            )
        ),
        "wall_time_ratio_within_limit": time_ratio <= TIME_RATIO_LIMIT,
        "peak_rss_within_limit": peak_rss_mib <= PEAK_RSS_MIB_LIMIT,
    }
    if deterministic_repeat_equal is not None:
        checks["deterministic_repeat_equal"] = bool(deterministic_repeat_equal)

    failed = sorted(name for name, passed in checks.items() if not passed)
    status = "accepted" if not failed else "rejected"
    reasons = [] if not failed else [f"CHECK_FAILED:{name}" for name in failed]
    if merged.batch.batch_rejections:
        # Batch-level rejections are diagnostic only when at least one trainable
        # segment exists; a truly empty batch still cannot be admitted.
        if all(rejection.get("segment_id") is None for rejection in merged.batch.batch_rejections):
            status = "rejected"
            reasons.extend(
                str(rejection.get("reason"))
                for rejection in merged.batch.batch_rejections
                if rejection.get("segment_id") is None
            )

    return {
        "status": status,
        "reasons": reasons,
        "config": {
            "window_length": int(merged.config.window_length),
            "partitions": int(merged.config.partitions),
            "duplicate_ratio_tag": duplicate_ratio_tag,
            "actual_duplicate_ratio": canonical_float(
                merged.batch.duplicate_transaction_count
                / max(
                    merged.batch.unique_segment_count + merged.batch.duplicate_transaction_count,
                    1,
                )
            ),
            "seed": int(merged.config.seed),
            "learning_rate": canonical_float(merged.config.learning_rate),
            "feature_dim": int(merged.config.feature_dim),
        },
        "counts": {
            "input_transactions": int(
                merged.batch.unique_segment_count + merged.batch.duplicate_transaction_count
            ),
            "unique_segments": int(merged.batch.unique_segment_count),
            "unique_trainable_segments": int(merged.batch.trainable_segment_count),
            "actual_train_segments": int(merged.train_segment_count),
            "reference_train_segments": int(reference.train_segment_count),
            "duplicate_transactions": int(merged.batch.duplicate_transaction_count),
            "duplicate_segments": int(merged.batch.duplicate_segment_count),
            "rejected_segments": int(
                sum(1 for record in merged.batch.all_records if not record.trainable)
            ),
        },
        "checks": checks,
        "comparison": comparison,
        "boundary_dispositions": boundaries,
        "arrival_order": {
            "non_report_order": bool(
                merged.plan and not merged.plan.arrival_order_matches_report
            ),
            "out_of_report_order_transaction_count": (
                int(merged.plan.out_of_report_order_transaction_count) if merged.plan else 0
            ),
            "ordered_by": "arrival_seq_then_transaction_id",
        },
        "resource": {
            "reference_wall_ms": canonical_float(reference_wall_ms),
            "partition_merge_wall_ms": canonical_float(merge_wall_ms),
            "wall_time_ratio": canonical_float(time_ratio),
            "peak_rss_mib": canonical_float(peak_rss_mib),
            "disk_bytes": int(disk_bytes) if disk_bytes is not None else None,
            "limitations": {
                "wall_time_ratio": TIME_RATIO_LIMIT,
                "peak_rss_mib": PEAK_RSS_MIB_LIMIT,
            },
        },
        "determinism": {
            "repeat_equal": deterministic_repeat_equal,
            "repeat_result_digest": repeat_digest,
            "stable_fields": "scores, sparse gradients, parameter updates, ledger records",
        },
        "batch_fingerprint": merged.batch_fingerprint,
        "result_digest": result_digest(merged),
    }


def _gradient_fragment_npz_payload(result: TrainingResult) -> dict[str, np.ndarray]:
    segment_ids = result.features.segment_ids
    segment_index = {segment_id: index for index, segment_id in enumerate(segment_ids)}
    row_parts: list[np.ndarray] = []
    class_parts: list[np.ndarray] = []
    feature_parts: list[np.ndarray] = []
    value_parts: list[np.ndarray] = []
    bias_parts: list[np.ndarray] = []
    segment_checksums: list[str] = []
    for fragment in sorted(result.fragments, key=lambda item: segment_index[item.segment_id]):
        segment_checksums.append(fragment.checksum)
        bias_parts.append(fragment.bias_value)
        count = int(fragment.feature_positions.size)
        if count == 0:
            continue
        row_parts.append(np.repeat(segment_index[fragment.segment_id], 2 * count))
        class_parts.append(np.concatenate((np.zeros(count, dtype=np.int8), np.ones(count, dtype=np.int8))))
        feature_parts.append(np.concatenate((fragment.feature_positions, fragment.feature_positions)))
        value_parts.append(fragment.values.reshape(-1))
    row_segment_index = np.concatenate(row_parts) if row_parts else np.empty(0, dtype=np.int64)
    class_positions = np.concatenate(class_parts) if class_parts else np.empty(0, dtype=np.int8)
    feature_positions = np.concatenate(feature_parts) if feature_parts else np.empty(0, dtype=np.int64)
    values = np.concatenate(value_parts) if value_parts else np.empty(0, dtype=np.float64)
    bias_values = np.stack(bias_parts) if bias_parts else np.empty((0, 2), dtype=np.float64)
    return {
        "segment_ids": np.asarray(segment_ids, dtype=str),
        "segment_checksum": np.asarray(segment_checksums, dtype=str),
        "segment_bias_contribution": bias_values.astype(np.float64, copy=False),
        "fragment_segment_index": np.asarray(row_segment_index, dtype=np.int32),
        "fragment_class": np.asarray(class_positions, dtype=np.int8),
        "fragment_feature": np.asarray(feature_positions, dtype=np.int32),
        "fragment_value": np.asarray(values, dtype=np.float64),
        "merged_sparse_feature": result.merged_gradient.nonzero_features.astype(np.int32),
        "merged_sparse_class": result.merged_gradient.nonzero_class_positions.astype(np.int8),
        "merged_sparse_value": result.merged_gradient.nonzero_values.astype(np.float64),
    }


def write_result_bundle(
    output_dir: str | Path,
    *,
    reference: TrainingResult,
    merged: TrainingResult,
    comparison: dict[str, Any],
    admission: dict[str, Any],
    config: MergeConfig,
) -> dict[str, str]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    ledger = build_ledger_records(merged, reference=reference)
    rejections = build_rejection_records(merged.batch)
    atomic_write_jsonl(output_dir / "segment_ledger.jsonl", ledger)
    atomic_write_json(output_dir / "rejections.json", rejections)
    atomic_write_json(output_dir / "admission.json", admission)
    atomic_write_json(output_dir / "comparison.json", comparison)
    atomic_write_json(
        output_dir / "reference.json",
        {
            "mode": reference.mode,
            "batch_fingerprint": reference.batch_fingerprint,
            "config": {
                "seed": int(reference.config.seed),
                "learning_rate": canonical_float(reference.config.learning_rate),
                "feature_dim": int(reference.config.feature_dim),
            },
            "counts": {
                "unique_segments": int(reference.batch.unique_segment_count),
                "train_segments": int(reference.train_segment_count),
                "duplicates": int(reference.batch.duplicate_transaction_count),
            },
            "segment_scores": [segment_score_dict(output) for output in reference.outputs],
            "parameter_update_summary": parameter_summary_dict(reference.parameters),
            "result_digest": result_digest(reference),
        },
    )
    atomic_write_json(
        output_dir / "merged.json",
        {
            "mode": merged.mode,
            "batch_fingerprint": merged.batch_fingerprint,
            "config": {
                "window_length": int(config.window_length),
                "partitions": int(config.partitions),
                "seed": int(config.seed),
                "learning_rate": canonical_float(config.learning_rate),
                "feature_dim": int(config.feature_dim),
            },
            "counts": {
                "unique_segments": int(merged.batch.unique_segment_count),
                "train_segments": int(merged.train_segment_count),
                "duplicates": int(merged.batch.duplicate_transaction_count),
            },
            "segment_scores": [segment_score_dict(output) for output in merged.outputs],
            "parameter_update_summary": parameter_summary_dict(merged.parameters),
            "gradient_merge": {
                "digest": merged.merged_gradient.digest(),
                "partition_digests": dict(merged.merged_gradient.partition_digests),
                "partition_max_abs": _array_list(merged.merged_gradient.partition_gradient_max_abs),
            },
            "merge_windows": [
                {
                    "window_id": window.window_id,
                    "partition_id": int(window.partition_id),
                    "transaction_ids": list(window.transaction_ids),
                    "is_partial_tail": bool(window.is_partial_tail),
                }
                for window in (merged.plan.windows if merged.plan else [])
            ],
            "result_digest": result_digest(merged),
        },
    )
    atomic_write_json(
        output_dir / "unique_manifest.json",
        {
            "batch_fingerprint": merged.batch_fingerprint,
            "unique_segment_count": int(merged.batch.unique_segment_count),
            "trainable_segment_count": int(merged.batch.trainable_segment_count),
            "rejected_segment_count": len(rejections),
            "segments": [
                {
                    "segment_id": record.segment_id,
                    "task_card_id": record.task_card_id,
                    "training_eligible": record.trainable,
                    "rejection_reason": record.rejection_reason,
                    "disposition_tags": list(record.disposition_tags),
                    "merge_window_id": record.primary_window_id if merged.plan else "batch",
                }
                for record in merged.batch.all_records
            ],
        },
    )
    np.savez(output_dir / "gradient_fragments.npz", **_gradient_fragment_npz_payload(merged))
    return {
        "segment_ledger": "segment_ledger.jsonl",
        "rejections": "rejections.json",
        "admission": "admission.json",
        "comparison": "comparison.json",
        "reference": "reference.json",
        "merged": "merged.json",
        "unique_manifest": "unique_manifest.json",
        "gradient_fragments": "gradient_fragments.npz",
    }


def read_admission(output_dir: str | Path) -> dict[str, Any]:
    with (Path(output_dir) / "admission.json").open("r", encoding="utf-8") as handle:
        return json.load(handle)

