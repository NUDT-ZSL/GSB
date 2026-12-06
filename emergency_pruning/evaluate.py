from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from .config import PruneConfig
from .data import Sample
from .model import (
    TinyLM,
    count_nonzero_parameters,
    count_total_parameters,
    pad_token_sequences,
    softmax,
)
from .stats import activation_sparsity


def predict_samples(
    model: TinyLM, samples: list[Sample], label_order: list[str], batch_size: int = 32
) -> dict[str, dict[str, Any]]:
    predictions: dict[str, dict[str, Any]] = {}
    for start in range(0, len(samples), batch_size):
        batch = samples[start : start + batch_size]
        token_batch = pad_token_sequences([sample.token_ids for sample in batch])
        logits = model.forward(token_batch)
        probabilities = softmax(logits, axis=1)
        predicted_index = np.argmax(logits, axis=1)
        for offset, sample in enumerate(batch):
            index = int(predicted_index[offset])
            predictions[sample.sample_id] = {
                "sample_id": sample.sample_id,
                "pred_label_id": label_order[index],
                "pred_label_index": index,
                "confidence": float(probabilities[offset, index]),
            }
    return predictions


def _pair_key(true_label: str, predicted_label: str) -> tuple[str, str]:
    return true_label, predicted_label


def compare_predictions(
    base_predictions: dict[str, dict[str, Any]],
    pruned_predictions: dict[str, dict[str, Any]],
    validation_samples: list[Sample],
    label_order: list[str],
    label_names: dict[str, str],
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    label_metrics: dict[str, dict[str, Any]] = {}

    for sample in validation_samples:
        before = base_predictions[sample.sample_id]
        after = pruned_predictions[sample.sample_id]
        before_correct = before["pred_label_id"] == sample.label_id
        after_correct = after["pred_label_id"] == sample.label_id
        records.append(
            {
                "sample_id": sample.sample_id,
                "label_id": sample.label_id,
                "label_name": sample.label_name,
                "group_id": sample.group_id,
                "group_name": sample.group_name,
                "dependency_type": sample.dependency_type,
                "text": sample.text,
                "critical_channels": sample.critical_channels,
                "pred_before": before["pred_label_id"],
                "pred_after": after["pred_label_id"],
                "confidence_before": before["confidence"],
                "confidence_after": after["confidence"],
                "correct_before": bool(before_correct),
                "correct_after": bool(after_correct),
                "changed": before["pred_label_id"] != after["pred_label_id"],
                "harmful_flip": bool(before_correct and not after_correct),
                "improvement_flip": bool(not before_correct and after_correct),
            }
        )

    for label_id in label_order:
        label_records = [record for record in records if record["label_id"] == label_id]
        sample_count = len(label_records)
        before_correct_count = sum(record["correct_before"] for record in label_records)
        after_correct_count = sum(record["correct_after"] for record in label_records)
        changed_records = [record for record in label_records if record["changed"]]
        harmful_records = [record for record in label_records if record["harmful_flip"]]
        improvement_records = [record for record in label_records if record["improvement_flip"]]
        accuracy_before = before_correct_count / sample_count if sample_count else 0.0
        accuracy_after = after_correct_count / sample_count if sample_count else 0.0
        consistency = (
            sum(not record["changed"] for record in label_records) / sample_count if sample_count else 1.0
        )
        first_trigger = harmful_records[0] if harmful_records else None
        label_metrics[label_id] = {
            "label_id": label_id,
            "label_name": label_names.get(label_id, label_id),
            "sample_count": sample_count,
            "accuracy_before": accuracy_before,
            "accuracy_after": accuracy_after,
            "accuracy_drop": accuracy_before - accuracy_after,
            "consistency": consistency,
            "flip_count": len(changed_records),
            "flipped_sample_ids": [record["sample_id"] for record in changed_records],
            "harmful_flip_sample_ids": [record["sample_id"] for record in harmful_records],
            "improvement_flip_sample_ids": [record["sample_id"] for record in improvement_records],
            "first_trigger_sample_id": first_trigger["sample_id"] if first_trigger else None,
            "first_trigger_sample": first_trigger,
        }

    confusion: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        for phase, predicted in (("before", record["pred_before"]), ("after", record["pred_after"])):
            key = _pair_key(record["label_id"], predicted)
            entry = confusion.setdefault(
                key,
                {
                    "true_label_id": key[0],
                    "true_label_name": label_names.get(key[0], key[0]),
                    "predicted_label_id": key[1],
                    "predicted_label_name": label_names.get(key[1], key[1]),
                    "count_before": 0,
                    "count_after": 0,
                    "sample_ids_after": [],
                },
            )
            entry[f"count_{phase}"] += 1
            if phase == "after":
                entry["sample_ids_after"].append(record["sample_id"])

    confusion_pairs = [
        entry
        for entry in sorted(
            confusion.values(),
            key=lambda item: (label_order.index(item["true_label_id"]), label_order.index(item["predicted_label_id"])),
        )
        if entry["count_before"] > 0 or entry["count_after"] > 0
    ]

    flip_pairs: dict[tuple[str, str, str], dict[str, Any]] = {}
    for record in records:
        if not record["changed"]:
            continue
        key = (record["label_id"], record["pred_before"], record["pred_after"])
        entry = flip_pairs.setdefault(
            key,
            {
                "true_label_id": record["label_id"],
                "true_label_name": record["label_name"],
                "pred_before": record["pred_before"],
                "pred_after": record["pred_after"],
                "count": 0,
                "sample_ids": [],
                "harmful_count": 0,
            },
        )
        entry["count"] += 1
        entry["sample_ids"].append(record["sample_id"])
        entry["harmful_count"] += int(record["harmful_flip"])

    first_degraded_label = None
    for label_id in label_order:
        metric = label_metrics[label_id]
        if metric["accuracy_drop"] > 1.0e-12:
            first_degraded_label = {
                "label_id": label_id,
                "label_name": metric["label_name"],
                "accuracy_before": metric["accuracy_before"],
                "accuracy_after": metric["accuracy_after"],
                "accuracy_drop": metric["accuracy_drop"],
                "trigger_sample_id": metric["first_trigger_sample_id"],
                "trigger_sample": metric["first_trigger_sample"],
            }
            break

    total = len(records)
    overall = {
        "sample_count": total,
        "accuracy_before": sum(record["correct_before"] for record in records) / total if total else 0.0,
        "accuracy_after": sum(record["correct_after"] for record in records) / total if total else 0.0,
        "consistency": sum(not record["changed"] for record in records) / total if total else 1.0,
        "flip_count": sum(record["changed"] for record in records),
        "harmful_flip_count": sum(record["harmful_flip"] for record in records),
        "improvement_flip_count": sum(record["improvement_flip"] for record in records),
    }

    return {
        "records": records,
        "labels": label_metrics,
        "overall": overall,
        "confusion_pairs": confusion_pairs,
        "flip_pairs": list(flip_pairs.values()),
        "first_degraded_label": first_degraded_label,
    }


def benchmark_latency(
    model: TinyLM, token_batch: np.ndarray, repeats: int, warmup: int
) -> dict[str, float]:
    for _ in range(warmup):
        model.forward(token_batch)
    timings_ms: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        model.forward(token_batch)
        timings_ms.append((time.perf_counter() - start) * 1000.0)
    timings = np.asarray(timings_ms, dtype=np.float64)
    batch_size = int(token_batch.shape[0])
    return {
        "batch_size": batch_size,
        "repeats": repeats,
        "warmup": warmup,
        "latency_median_ms": float(np.median(timings)),
        "latency_mean_ms": float(np.mean(timings)),
        "latency_min_ms": float(np.min(timings)),
        "latency_p95_ms": float(np.quantile(timings, 0.95)),
        "latency_per_sample_ms": float(np.median(timings) / batch_size),
    }


def measure_efficiency(
    base_model: TinyLM,
    pruned_model: TinyLM,
    validation_samples: list[Sample],
    config: PruneConfig,
) -> dict[str, Any]:
    target_batch_size = min(int(config.benchmark_batch_size), max(1, len(validation_samples) * 8))
    tile_count = max(1, math.ceil(target_batch_size / max(len(validation_samples), 1)))
    benchmark_samples = (validation_samples * tile_count)[:target_batch_size]
    token_batch = pad_token_sequences([sample.token_ids for sample in benchmark_samples])
    before_latency = benchmark_latency(
        base_model, token_batch, config.benchmark_repeats, config.benchmark_warmup
    )
    after_latency = benchmark_latency(
        pruned_model, token_batch, config.benchmark_repeats, config.benchmark_warmup
    )
    before_sparsity = activation_sparsity(base_model, benchmark_samples, batch_size=len(benchmark_samples))
    after_sparsity = activation_sparsity(pruned_model, benchmark_samples, batch_size=len(benchmark_samples))

    before_nonzero = count_nonzero_parameters(base_model.weights)
    after_nonzero = count_nonzero_parameters(pruned_model.weights)
    before_total = count_total_parameters(base_model.weights)
    after_total = count_total_parameters(pruned_model.weights)
    speedup = before_latency["latency_median_ms"] / max(after_latency["latency_median_ms"], 1.0e-12)
    return {
        "benchmark_batch_size": len(benchmark_samples),
        "benchmark_source_sample_count": len(validation_samples),
        "benchmark_tile_count": tile_count,
        "benchmark_source_sample_ids": [sample.sample_id for sample in validation_samples],
        "before": {
            "latency": before_latency,
            "activation_sparsity": before_sparsity,
            "nonzero_parameters": before_nonzero,
            "total_parameters": before_total,
        },
        "after": {
            "latency": after_latency,
            "activation_sparsity": after_sparsity,
            "nonzero_parameters": after_nonzero,
            "total_parameters": after_total,
        },
        "speedup": float(speedup),
        "latency_reduction_ratio": float(1.0 - after_latency["latency_median_ms"] / before_latency["latency_median_ms"]),
        "nonzero_parameter_reduction_ratio": float(1.0 - after_nonzero / max(before_nonzero, 1)),
        "total_parameter_reduction_ratio": float(1.0 - after_total / max(before_total, 1)),
    }
