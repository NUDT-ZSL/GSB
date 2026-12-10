from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .parameters import ParameterBundle
from .schedule import TrainConfig, build_windows
from .schema import Record, summarize_records


@dataclass
class RecordGradient:
    embedding_hit_delta: np.ndarray
    classifier_weight_gradient: np.ndarray
    classifier_bias_gradient: np.ndarray
    loss: float


@dataclass
class TrainingResult:
    config: TrainConfig
    gradients: dict[str, np.ndarray]
    updated_parameters: dict[str, np.ndarray]
    optimizer_state_arrays: dict[str, np.ndarray]
    optimizer_step: int
    record_losses: np.ndarray
    accounting_rows: list[dict[str, Any]]
    window_rows: list[dict[str, Any]]
    attribution_rows: list[dict[str, Any]]
    pair_record: np.ndarray
    pair_index: np.ndarray
    pair_count: np.ndarray
    summary: dict[str, Any]
    tensor_hashes: dict[str, str]


def _stable_softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits)
    exponentials = np.exp(shifted)
    return exponentials / np.sum(exponentials)


def compute_record_gradient(
    record: Record,
    bundle: ParameterBundle,
    total_weight: float,
) -> RecordGradient:
    embedding = bundle.parameters["embedding.weight"]
    classifier_weight = bundle.parameters["classifier.weight"]
    classifier_bias = bundle.parameters["classifier.bias"]
    embedding_dim = bundle.embedding_dim

    valid_positions = record.valid_positions
    valid_indices = np.asarray(
        [record.indices[position] for position in valid_positions],
        dtype=np.int64,
    )
    valid_count = len(valid_positions)

    if valid_count:
        pooled = embedding[valid_indices].mean(axis=0)
    else:
        pooled = np.zeros(embedding_dim, dtype=np.float64)

    logits = classifier_weight @ pooled + classifier_bias
    probabilities = _stable_softmax(logits)
    loss = float(
        -math.log(max(float(probabilities[record.label]), np.finfo(np.float64).tiny))
    )

    logit_gradient = probabilities.copy()
    logit_gradient[record.label] -= 1.0
    pool_gradient = classifier_weight.T @ logit_gradient

    scale = record.weight / total_weight
    if valid_count:
        embedding_hit_delta = scale * pool_gradient / valid_count
    else:
        embedding_hit_delta = np.zeros(embedding_dim, dtype=np.float64)

    classifier_weight_gradient = scale * np.outer(logit_gradient, pooled)
    classifier_bias_gradient = scale * logit_gradient

    return RecordGradient(
        embedding_hit_delta=embedding_hit_delta,
        classifier_weight_gradient=classifier_weight_gradient,
        classifier_bias_gradient=classifier_bias_gradient,
        loss=loss,
    )


def _disposition(record: Record) -> tuple[str, bool, bool, str]:
    if record.weight == 0.0:
        return (
            "WEIGHT_ZERO_NOT_PARTICIPATING",
            False,
            False,
            "样本权重为 0，按全局加权损失口径不产生梯度",
        )
    if record.valid_count == 0:
        if record.length == 0:
            status = "EMPTY_SEQUENCE_CLASSIFIER_ONLY"
            reason = "空触点序列使用零向量池化；分类层仍获得该记录的偏置/权重梯度，嵌入行无贡献"
        elif record.tail_padding == record.length:
            status = "WHOLE_PADDING_CLASSIFIER_ONLY"
            reason = "整段均为尾部补齐且掩码全零；补齐位置不命中嵌入梯度，分类层仍处理该标记类别"
        else:
            status = "ZERO_VALID_CLASSIFIER_ONLY"
            reason = "没有有效触点；零向量池化仅向分类层传播梯度，嵌入行无贡献"
        return status, False, True, reason
    return (
        "ACTIVE_EMBEDDING_AND_CLASSIFIER",
        True,
        True,
        f"{record.valid_count} 个有效触点参与嵌入与分类层梯度",
    )


def _sha256_array(array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(array).view(np.uint8).tobytes()).hexdigest()


def merge_embedding_contributions(
    bundle: ParameterBundle,
    embedding_deltas: np.ndarray,
    pair_record: np.ndarray,
    pair_index: np.ndarray,
    pair_count: np.ndarray,
) -> np.ndarray:
    gradient = np.zeros((bundle.vocab_size, bundle.embedding_dim), dtype=np.float64)
    if pair_record.size == 0:
        return gradient

    canonical_order = np.lexsort((pair_index, pair_record))
    ordered_record = pair_record[canonical_order]
    ordered_index = pair_index[canonical_order]
    ordered_count = pair_count[canonical_order]

    chunk_size = 8192
    for start in range(0, ordered_record.size, chunk_size):
        end = min(start + chunk_size, ordered_record.size)
        records = ordered_record[start:end]
        indices = ordered_index[start:end]
        counts = ordered_count[start:end]
        values = counts[:, None] * embedding_deltas[records]
        np.add.at(gradient, indices, values)
    return gradient


def run_training(
    records: list[Record],
    bundle: ParameterBundle,
    config: TrainConfig,
    *,
    optimizer_update: bool = True,
) -> TrainingResult:
    config.validate()
    count = len(records)
    total_weight = float(sum(record.weight for record in records))
    if total_weight <= 0.0:
        raise ValueError("样本权重合计必须为正数，才能定义全局加权交叉熵梯度")

    embedding_deltas = np.zeros((count, bundle.embedding_dim), dtype=np.float64)
    classifier_weight_deltas = np.zeros(
        (count, bundle.num_classes, bundle.embedding_dim), dtype=np.float64
    )
    classifier_bias_deltas = np.zeros((count, bundle.num_classes), dtype=np.float64)
    record_losses = np.zeros(count, dtype=np.float64)
    record_window = np.zeros(count, dtype=np.int64)
    record_microbatch = np.zeros(count, dtype=np.int64)

    pair_record_list: list[int] = []
    pair_index_list: list[int] = []
    pair_count_list: list[int] = []
    accounting_rows: list[dict[str, Any]] = []
    window_rows: list[dict[str, Any]] = []
    microbatch_counter = 0

    windows = build_windows(records, config)
    for window in windows:
        window_weight = 0.0
        window_valid_weight = 0.0
        window_tail_slots = 0
        window_weighted_tail = 0.0
        window_weighted_loss = 0.0
        window_valid_hits = 0

        for microbatch in window.microbatches:
            microbatch_counter += 1
            for position in microbatch:
                record = records[position]
                contribution = compute_record_gradient(record, bundle, total_weight)
                embedding_deltas[position] = contribution.embedding_hit_delta
                classifier_weight_deltas[position] = contribution.classifier_weight_gradient
                classifier_bias_deltas[position] = contribution.classifier_bias_gradient
                record_losses[position] = contribution.loss
                record_window[position] = window.window_id
                record_microbatch[position] = microbatch_counter

                unique_indices, occurrence_counts = np.unique(
                    np.asarray(
                        [record.indices[p] for p in record.valid_positions],
                        dtype=np.int64,
                    ),
                    return_counts=True,
                )
                for contact_index, occurrence_count in zip(unique_indices, occurrence_counts):
                    pair_record_list.append(position)
                    pair_index_list.append(int(contact_index))
                    pair_count_list.append(int(occurrence_count))

                status, embedding_participates, classifier_participates, reason = _disposition(record)
                window_weight += record.weight
                window_valid_weight += record.weighted_valid_contacts
                window_tail_slots += record.tail_padding
                window_weighted_tail += record.weighted_tail_slots
                window_valid_hits += record.valid_count
                window_weighted_loss += record.weight * contribution.loss

                accounting_rows.append(
                    {
                        "record_id": record.record_id,
                        "source_line": record.line_number,
                        "label": record.label,
                        "collection_order": record.order_number,
                        "sample_weight": record.weight,
                        "declared_length": record.length,
                        "index_count": len(record.indices),
                        "mask_valid_count": record.valid_count,
                        "tail_padding_length": record.tail_padding,
                        "valid_contact_weight": record.weighted_valid_contacts,
                        "tail_padding_occupancy": record.weighted_tail_slots,
                        "tail_padding_gradient_contribution": 0.0,
                        "window_id": window.window_id,
                        "microbatch_id": microbatch_counter,
                        "embedding_update": embedding_participates,
                        "classifier_update": classifier_participates,
                        "disposition": status,
                        "disposition_reason": reason,
                    }
                )

        window_rows.append(
            {
                "window_id": window.window_id,
                "record_count": len(window.positions),
                "microbatch_count": len(window.microbatches),
                "record_ids": ";".join(str(records[position].record_id) for position in window.positions),
                "sample_weight_sum": window_weight,
                "valid_contact_weight": window_valid_weight,
                "valid_contact_hits": window_valid_hits,
                "tail_padding_slots": window_tail_slots,
                "tail_padding_occupancy": window_weighted_tail,
                "weighted_loss_numerator": window_weighted_loss,
                "window_mean_weighted_loss": window_weighted_loss / window_weight if window_weight else 0.0,
            }
        )

    pair_record = np.asarray(pair_record_list, dtype=np.int64)
    pair_index = np.asarray(pair_index_list, dtype=np.int64)
    pair_count = np.asarray(pair_count_list, dtype=np.int64)

    gradients = {
        "embedding.weight": merge_embedding_contributions(
            bundle, embedding_deltas, pair_record, pair_index, pair_count
        ),
        "classifier.weight": classifier_weight_deltas.sum(axis=0),
        "classifier.bias": classifier_bias_deltas.sum(axis=0),
    }

    if optimizer_update:
        from .optim import adam_update

        updated_parameters, optimizer_state_arrays, optimizer_step = adam_update(bundle, gradients)
    else:
        updated_parameters = {name: array.copy() for name, array in bundle.parameters.items()}
        optimizer_state_arrays = {}
        optimizer_step = int(bundle.optimizer_state_dict.get("state", {}).get(0, {}).get("step", 0)) if bundle.optimizer_state_dict else 0

    attribution_rows = _build_attribution_rows(
        records,
        pair_record,
        pair_index,
        pair_count,
        embedding_deltas,
        record_window,
        record_microbatch,
    )

    summary = _build_summary(
        records=records,
        config=config,
        windows=windows,
        record_losses=record_losses,
        total_weight=total_weight,
        gradients=gradients,
        updated_parameters=updated_parameters,
        optimizer_step=optimizer_step,
        pair_count=pair_count,
    )
    tensor_hashes = {name: _sha256_array(array) for name, array in gradients.items()}
    tensor_hashes.update(
        {f"updated::{name}": _sha256_array(array) for name, array in updated_parameters.items()}
    )

    return TrainingResult(
        config=config,
        gradients=gradients,
        updated_parameters=updated_parameters,
        optimizer_state_arrays=optimizer_state_arrays,
        optimizer_step=optimizer_step,
        record_losses=record_losses,
        accounting_rows=accounting_rows,
        window_rows=window_rows,
        attribution_rows=attribution_rows,
        pair_record=pair_record,
        pair_index=pair_index,
        pair_count=pair_count,
        summary=summary,
        tensor_hashes=tensor_hashes,
    )


def _build_attribution_rows(
    records: list[Record],
    pair_record: np.ndarray,
    pair_index: np.ndarray,
    pair_count: np.ndarray,
    embedding_deltas: np.ndarray,
    record_window: np.ndarray,
    record_microbatch: np.ndarray,
) -> list[dict[str, Any]]:
    if pair_record.size == 0:
        return []
    canonical_order = np.lexsort((pair_index, pair_record))
    rows: list[dict[str, Any]] = []
    for ordered_position in canonical_order:
        position = int(pair_record[ordered_position])
        contact_index = int(pair_index[ordered_position])
        occurrence_count = int(pair_count[ordered_position])
        contribution_vector = occurrence_count * embedding_deltas[position]
        record = records[position]
        rows.append(
            {
                "record_id": record.record_id,
                "source_line": record.line_number,
                "label": record.label,
                "contact_index": contact_index,
                "occurrence_count": occurrence_count,
                "window_id": int(record_window[position]),
                "microbatch_id": int(record_microbatch[position]),
                "contribution_l2": float(np.linalg.norm(contribution_vector)),
                "contribution_sha256": hashlib.sha256(
                    np.ascontiguousarray(contribution_vector).view(np.uint8).tobytes()
                ).hexdigest(),
            }
        )
    return rows


def _build_summary(
    *,
    records: list[Record],
    config: TrainConfig,
    windows: list[Any],
    record_losses: np.ndarray,
    total_weight: float,
    gradients: dict[str, np.ndarray],
    updated_parameters: dict[str, np.ndarray],
    optimizer_step: int,
    pair_count: np.ndarray,
) -> dict[str, Any]:
    sample_summary = summarize_records(records)
    weighted_loss_numerator = math.fsum(
        record.weight * float(record_losses[position])
        for position, record in enumerate(records)
    )
    return {
        "kernel_format": "haptic-touch-kernel/1",
        "config": {
            "microbatch_size": config.microbatch_size,
            "accumulation_window_records": config.accumulation_window_records,
            "order": config.order,
            "seed": config.seed,
        },
        "record_count": len(records),
        "window_count": len(windows),
        "microbatch_count": sum(window.microbatch_count if hasattr(window, "microbatch_count") else len(window.microbatches)
                                for window in windows),
        "optimizer_updates": 1,
        "optimizer_step": optimizer_step,
        "total_sample_weight": total_weight,
        "weighted_loss": weighted_loss_numerator / total_weight,
        "mean_record_loss": float(np.mean(record_losses)),
        "sample_summary": sample_summary,
        "distinct_record_index_pairs": int(pair_count.size),
        "gradient_norms": {name: float(np.linalg.norm(array)) for name, array in gradients.items()},
        "updated_parameter_norms": {
            name: float(np.linalg.norm(array)) for name, array in updated_parameters.items()
        },
    }
