from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import numpy as np
import torch

from .dataset import load_image_array, manifest_samples
from .model import preprocess_array


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values, dtype=np.float64), percentile))


def latency_statistics(values_ms: list[float]) -> dict[str, float]:
    if not values_ms:
        return {
            "mean_ms": 0.0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "p99_ms": 0.0,
            "min_ms": 0.0,
            "max_ms": 0.0,
        }
    return {
        "mean_ms": float(np.mean(values_ms)),
        "p50_ms": _percentile(values_ms, 50),
        "p95_ms": _percentile(values_ms, 95),
        "p99_ms": _percentile(values_ms, 99),
        "min_ms": float(np.min(values_ms)),
        "max_ms": float(np.max(values_ms)),
    }


def evaluate_single_image_latency(
    model: torch.nn.Module,
    manifest: dict[str, Any],
    split_dir: str | Path,
    *,
    warmup: int = 8,
    repeats: int = 3,
) -> dict[str, Any]:
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    model.eval()
    config = getattr(model, "config")
    input_size = int(config.input_size)
    samples = manifest_samples(manifest, split_dir)
    labels = np.asarray([sample["class_id"] for sample in samples], dtype=np.int64)
    images = [load_image_array(sample["absolute_path"]) for sample in samples]
    inputs = [preprocess_array(image, input_size) for image in images]

    if not inputs:
        raise ValueError("validation manifest has no samples")

    with torch.inference_mode():
        for index in range(min(warmup, len(inputs))):
            model(inputs[index])

    predictions: list[int] = []
    confidences: list[float] = []
    latencies_ms: list[float] = []
    per_sample: list[dict[str, Any]] = []
    for sample, tensor, label in zip(samples, inputs, labels):
        started = time.perf_counter()
        with torch.inference_mode():
            for _ in range(repeats):
                logits = model(tensor)
            probabilities = torch.softmax(logits, dim=1)
            confidence, prediction = torch.max(probabilities, dim=1)
        elapsed_ms = (time.perf_counter() - started) * 1000.0 / repeats
        predicted_class = int(prediction.item())
        confidence_value = float(confidence.item())
        predictions.append(predicted_class)
        confidences.append(confidence_value)
        latencies_ms.append(elapsed_ms)
        per_sample.append(
            {
                "index": int(sample["index"]),
                "sample_id": sample["sample_id"],
                "label": int(label),
                "predicted_class": predicted_class,
                "confidence": confidence_value,
                "latency_ms": elapsed_ms,
            }
        )

    correct = sum(
        1
        for predicted, label in zip(predictions, labels)
        if int(predicted) == int(label)
    )
    accuracy = correct / len(labels)
    stats = latency_statistics(latencies_ms)
    classes = np.asarray(list(range(int(config.num_classes))), dtype=np.int64)
    per_class_accuracy = {}
    for class_id in classes:
        indices = np.flatnonzero(labels == class_id)
        if len(indices) == 0:
            continue
        class_correct = sum(
            1
            for index in indices
            if predictions[int(index)] == int(class_id)
        )
        per_class_accuracy[int(class_id)] = class_correct / len(indices)

    return {
        "accuracy": float(accuracy),
        "correct": int(correct),
        "total": int(len(labels)),
        "avg_latency_ms": stats["mean_ms"],
        "latency_p50_ms": stats["p50_ms"],
        "latency_p95_ms": stats["p95_ms"],
        "latency_p99_ms": stats["p99_ms"],
        "latency_min_ms": stats["min_ms"],
        "latency_max_ms": stats["max_ms"],
        "mean_confidence": float(np.mean(confidences)) if confidences else 0.0,
        "per_class_accuracy": per_class_accuracy,
        "per_sample": per_sample,
    }


def public_evaluation(metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in metrics.items()
        if key != "per_sample"
    }
