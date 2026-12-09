"""Reference and partition-merged training paths."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np
import torch

from .canonical import attach_window_provenance, canonicalize_transactions, plan_partitions
from .features import build_feature_set
from .model import (
    GradientFragment,
    MergedGradient,
    apply_gradient_step,
    autograd_reference_gradient,
    build_features,
    initialize_model,
    make_gradient_fragment,
    merge_gradient_fragments,
    model_digest,
    predict_feature_set,
)
from .types import (
    CanonicalBatch,
    FeatureSet,
    InputError,
    MergeConfig,
    PartitionPlan,
    SegmentRecord,
    SegmentTransaction,
    canonical_float,
    relative_error,
)


@dataclass
class SegmentOutput:
    segment_id: str
    task_card_id: str
    label: int
    logits: np.ndarray
    probabilities: np.ndarray
    decision: int
    loss: float
    provenance: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParameterSummary:
    initial_digest: str
    final_digest: str
    initial_weight: np.ndarray
    initial_bias: np.ndarray
    gradient_weight: np.ndarray
    gradient_bias: np.ndarray
    update_weight: np.ndarray
    update_bias: np.ndarray
    final_weight: np.ndarray
    final_bias: np.ndarray
    loss_before: float
    loss_after: float
    gradient_sparse_features: np.ndarray
    gradient_sparse_classes: np.ndarray
    gradient_sparse_values: np.ndarray
    touched_feature_count: int
    fragment_count: int
    sparse_fragment_entries: int
    autograd_weight_max_abs_error: float
    autograd_bias_max_abs_error: float


@dataclass
class TrainingResult:
    mode: str
    config: MergeConfig
    batch: CanonicalBatch
    plan: PartitionPlan | None
    features: FeatureSet
    outputs: list[SegmentOutput]
    parameters: ParameterSummary
    merged_gradient: MergedGradient
    fragments: list[GradientFragment]
    timings_ms: dict[str, float]
    batch_fingerprint: str

    @property
    def output_by_id(self) -> dict[str, SegmentOutput]:
        return {output.segment_id: output for output in self.outputs}

    @property
    def train_segment_count(self) -> int:
        return len(self.outputs)


def _loss_for_outputs(outputs: Iterable[SegmentOutput]) -> float:
    losses = [output.loss for output in outputs]
    return float(np.mean(losses)) if losses else 0.0


def _outputs_from_predictions(
    records: list[SegmentRecord],
    predictions: dict[str, np.ndarray],
    *,
    partition_plan: PartitionPlan | None,
) -> list[SegmentOutput]:
    outputs: list[SegmentOutput] = []
    for index, record in enumerate(records):
        provenance: dict[str, Any] = {
            "task_card_id": record.task_card_id,
            "merge_window_id": record.primary_window_id if partition_plan else "batch",
            "partition_id": record.primary_partition if partition_plan else 0,
            "retained_transaction_id": record.retained_transaction_id,
            "duplicate_transaction_ids": [
                transaction_id
                for transaction_id in record.transaction_ids
                if transaction_id != record.retained_transaction_id
            ],
            "encounter_transaction_ids": list(record.transaction_ids),
            "encounter_window_ids": list(record.window_ids) if partition_plan else ["batch"],
            "disposition_tags": list(record.disposition_tags),
        }
        outputs.append(
            SegmentOutput(
                segment_id=record.segment_id,
                task_card_id=record.task_card_id,
                label=record.label,
                logits=predictions["logits"][index],
                probabilities=predictions["probabilities"][index],
                decision=int(predictions["decisions"][index]),
                loss=float(predictions["losses"][index]),
                provenance=provenance,
            )
        )
    return outputs


def _train_from_fragments(
    *,
    mode: str,
    config: MergeConfig,
    batch: CanonicalBatch,
    plan: PartitionPlan | None,
    features: FeatureSet,
    fragments: list[GradientFragment],
    timings_ms: dict[str, float],
    model,
) -> TrainingResult:
    canonical_order = features.segment_ids
    gradient_start = time.perf_counter()
    merged = merge_gradient_fragments(
        fragments,
        feature_dim=config.feature_dim,
        canonical_segment_order=canonical_order,
    )
    gradient_ms = (time.perf_counter() - gradient_start) * 1000.0

    update_start = time.perf_counter()
    update = apply_gradient_step(model, merged, config.learning_rate)
    update_ms = (time.perf_counter() - update_start) * 1000.0

    predict_start = time.perf_counter()
    predictions = predict_feature_set(model, features)
    outputs = _outputs_from_predictions(batch.records, predictions, partition_plan=plan)
    prediction_ms = (time.perf_counter() - predict_start) * 1000.0

    before_digest = timings_ms.pop("_initial_digest")
    initial_weight = timings_ms.pop("_initial_weight")
    initial_bias = timings_ms.pop("_initial_bias")
    initial_state = {
        "weight": np.asarray(initial_weight),
        "bias": np.asarray(initial_bias),
    }
    final_state = model.state_arrays()
    initial_model = initialize_model(config.feature_dim, config.seed)
    initial_model.load_state_dict(
        {
            "weight": torch.from_numpy(initial_state["weight"]),
            "bias": torch.from_numpy(initial_state["bias"]),
        }
    )
    # Autograd on the pre-step model is an independent cross-check of the
    # hand-built, mask-aware sparse merge.
    autograd_weight, autograd_bias, _ = autograd_reference_gradient(initial_model, features)
    autograd_weight_error = float(np.max(np.abs(merged.weight - autograd_weight), initial=0.0))
    autograd_bias_error = float(np.max(np.abs(merged.bias - autograd_bias), initial=0.0))

    loss_after = _loss_for_outputs(outputs)
    initial_predictions = predict_feature_set(initial_model, features)
    loss_before = float(np.mean(initial_predictions["losses"])) if len(outputs) else 0.0

    timings_ms.update(
        {
            "gradient_merge_ms": gradient_ms,
            "parameter_update_ms": update_ms,
            "prediction_ms": prediction_ms,
        }
    )
    timings_ms["total_train_ms"] = float(
        timings_ms.get("canonicalize_ms", 0.0)
        + timings_ms.get("window_plan_ms", 0.0)
        + timings_ms.get("feature_build_ms", 0.0)
        + timings_ms.get("fragment_build_ms", 0.0)
        + gradient_ms
        + update_ms
        + prediction_ms
    )

    parameters = ParameterSummary(
        initial_digest=before_digest,
        final_digest=model_digest(model),
        initial_weight=initial_state["weight"],
        initial_bias=initial_state["bias"],
        gradient_weight=merged.weight,
        gradient_bias=merged.bias,
        update_weight=update["weight"],
        update_bias=update["bias"],
        final_weight=final_state["weight"],
        final_bias=final_state["bias"],
        loss_before=loss_before,
        loss_after=loss_after,
        gradient_sparse_features=merged.nonzero_features,
        gradient_sparse_classes=merged.nonzero_class_positions,
        gradient_sparse_values=merged.nonzero_values,
        touched_feature_count=int(merged.touched_features.size),
        fragment_count=merged.fragment_count,
        sparse_fragment_entries=merged.sparse_fragment_entries,
        autograd_weight_max_abs_error=autograd_weight_error,
        autograd_bias_max_abs_error=autograd_bias_error,
    )
    return TrainingResult(
        mode=mode,
        config=config,
        batch=batch,
        plan=plan,
        features=features,
        outputs=outputs,
        parameters=parameters,
        merged_gradient=merged,
        fragments=fragments,
        timings_ms=timings_ms,
        batch_fingerprint=batch.batch_fingerprint,
    )


def run_batch_reference(
    transactions: list[SegmentTransaction],
    config: MergeConfig,
) -> TrainingResult:
    overall_start = time.perf_counter()
    canonical_start = time.perf_counter()
    batch = canonicalize_transactions(
        transactions,
        high_missing_threshold=config.high_missing_threshold,
    )
    canonical_ms = (time.perf_counter() - canonical_start) * 1000.0
    if not batch.trainable_records:
        raise InputError("cannot build a batch reference without a trainable segment")

    feature_start = time.perf_counter()
    features = build_features(batch.trainable_records, config.feature_dim)
    feature_ms = (time.perf_counter() - feature_start) * 1000.0

    model = initialize_model(config.feature_dim, config.seed)
    fragment_start = time.perf_counter()
    fragments = [
        make_gradient_fragment(
            model,
            features,
            index,
            partition_id=0,
            window_id="batch",
            total_segment_count=features.count,
        )
        for index in range(features.count)
    ]
    fragment_ms = (time.perf_counter() - fragment_start) * 1000.0

    timings = {
        "canonicalize_ms": canonical_ms,
        "feature_build_ms": feature_ms,
        "fragment_build_ms": fragment_ms,
        "batch_total_ms": (time.perf_counter() - overall_start) * 1000.0,
        "_initial_digest": model_digest(model),
        "_initial_weight": model.state_arrays()["weight"],
        "_initial_bias": model.state_arrays()["bias"],
    }
    return _train_from_fragments(
        mode="batch_reference",
        config=config,
        batch=batch,
        plan=None,
        features=features,
        fragments=fragments,
        timings_ms=timings,
        model=model,
    )


def run_partition_merge(
    transactions: list[SegmentTransaction],
    config: MergeConfig,
) -> TrainingResult:
    overall_start = time.perf_counter()
    canonical_start = time.perf_counter()
    batch = canonicalize_transactions(
        transactions,
        high_missing_threshold=config.high_missing_threshold,
    )
    canonical_ms = (time.perf_counter() - canonical_start) * 1000.0
    if not batch.trainable_records:
        raise InputError("cannot run partition merge without a trainable segment")

    plan_start = time.perf_counter()
    plan = plan_partitions(
        transactions,
        partitions=config.partitions,
        window_length=config.window_length,
        unique_trainable_segment_count=batch.trainable_segment_count,
    )
    attach_window_provenance(batch, plan)
    plan_ms = (time.perf_counter() - plan_start) * 1000.0

    feature_start = time.perf_counter()
    features = build_feature_set(batch.trainable_records, config.feature_dim)
    feature_ms = (time.perf_counter() - feature_start) * 1000.0

    model = initialize_model(config.feature_dim, config.seed)
    fragment_start = time.perf_counter()
    partition_indexes: dict[int, list[int]] = {}
    for index, record in enumerate(batch.trainable_records):
        partition_id = record.primary_partition
        if partition_id < 0:
            raise InputError(f"segment {record.segment_id} has no partition provenance")
        partition_indexes.setdefault(partition_id, []).append(index)

    fragments: list[GradientFragment] = []
    for partition_id in sorted(partition_indexes):
        for index in partition_indexes[partition_id]:
            record = batch.trainable_records[index]
            fragments.append(
                make_gradient_fragment(
                    model,
                    features,
                    index,
                    partition_id=partition_id,
                    window_id=record.primary_window_id,
                    total_segment_count=features.count,
                )
            )
    fragment_ms = (time.perf_counter() - fragment_start) * 1000.0

    timings = {
        "canonicalize_ms": canonical_ms,
        "window_plan_ms": plan_ms,
        "feature_build_ms": feature_ms,
        "fragment_build_ms": fragment_ms,
        "partition_total_ms": (time.perf_counter() - overall_start) * 1000.0,
        "_initial_digest": model_digest(model),
        "_initial_weight": model.state_arrays()["weight"],
        "_initial_bias": model.state_arrays()["bias"],
    }
    return _train_from_fragments(
        mode="partition_merge",
        config=config,
        batch=batch,
        plan=plan,
        features=features,
        fragments=fragments,
        timings_ms=timings,
        model=model,
    )

