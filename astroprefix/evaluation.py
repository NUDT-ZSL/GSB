"""Held-out prediction and deterministic metric construction."""

from __future__ import annotations

import json
from typing import Any, Sequence

import torch

from .config import (
    CATEGORIES,
    CATEGORY_LABELS,
    PAIR_KEYS,
    write_json,
)
from .dataset import PreparedDataset
from .prefix_model import PrefixClassifier


def predict_indices(
    model: PrefixClassifier,
    dataset: PreparedDataset,
    indices: Sequence[int],
    batch_size: int = 64,
) -> dict[str, Any]:
    model.eval()
    logits_batches: list[torch.Tensor] = []
    prefix_batches: list[torch.Tensor] = []
    with torch.no_grad():
        for start in range(0, len(indices), batch_size):
            batch_indices = list(indices[start : start + batch_size])
            batch = dataset.batch(batch_indices)
            logits, prefix = model(
                batch["token_ids"],
                batch["attention_mask"],
                batch["metadata"],
            )
            logits_batches.append(logits.cpu())
            prefix_batches.append(prefix.cpu())
    logits = torch.cat(logits_batches, dim=0)
    prefixes = torch.cat(prefix_batches, dim=0)
    probabilities = torch.softmax(logits, dim=-1)
    predictions = probabilities.argmax(dim=-1)
    return {
        "logits": logits,
        "probabilities": probabilities,
        "predictions": predictions,
        "prefixes": prefixes,
    }


def _accuracy(correct: int, total: int) -> float:
    if total == 0:
        return 0.0
    return round(correct / total, 6)


def evaluate_predictions(
    records: list[dict[str, Any]],
    predictions: torch.Tensor,
    probabilities: torch.Tensor,
) -> dict[str, Any]:
    predicted_labels = [CATEGORIES[int(index)] for index in predictions.tolist()]
    correct_all = 0
    correct_disagreement = 0
    correct_consistent = 0
    disagreement_total = 0
    consistent_total = 0
    pair_correct = {pair: 0 for pair in PAIR_KEYS}
    pair_total = {pair: 0 for pair in PAIR_KEYS}
    per_class = {
        category: {"correct": 0, "total": 0}
        for category in CATEGORIES
    }

    for record, predicted in zip(records, predicted_labels, strict=True):
        actual = record["hidden_class"]
        is_correct = predicted == actual
        correct_all += int(is_correct)
        per_class[actual]["total"] += 1
        per_class[actual]["correct"] += int(is_correct)
        if record["disagreement_label"]:
            disagreement_total += 1
            correct_disagreement += int(is_correct)
            pair = record["confusion_pair"]
            if pair is not None:
                pair_total[pair] += 1
                pair_correct[pair] += int(is_correct)
        else:
            consistent_total += 1
            correct_consistent += int(is_correct)

    pair_metrics: dict[str, dict[str, Any]] = {}
    for pair in PAIR_KEYS:
        left, right = pair.split("__")
        pair_metrics[pair] = {
            "classes": [left, right],
            "display": f"{CATEGORY_LABELS[left]} / {CATEGORY_LABELS[right]}",
            "correct": pair_correct[pair],
            "total": pair_total[pair],
            "accuracy": _accuracy(pair_correct[pair], pair_total[pair]),
        }

    class_metrics = {
        category: {
            "display": CATEGORY_LABELS[category],
            "correct": values["correct"],
            "total": values["total"],
            "accuracy": _accuracy(values["correct"], values["total"]),
        }
        for category, values in per_class.items()
    }
    return {
        "sample_count": len(records),
        "overall_accuracy": _accuracy(correct_all, len(records)),
        "disagreement_accuracy": _accuracy(
            correct_disagreement, disagreement_total
        ),
        "consistent_accuracy": _accuracy(
            correct_consistent, consistent_total
        ),
        "disagreement_sample_count": disagreement_total,
        "consistent_sample_count": consistent_total,
        "disagreement_minus_consistent_accuracy": round(
            _accuracy(correct_disagreement, disagreement_total)
            - _accuracy(correct_consistent, consistent_total),
            6,
        ),
        "pair_metrics": pair_metrics,
        "class_metrics": class_metrics,
    }


def prediction_rows(
    records: list[dict[str, Any]],
    predictions: torch.Tensor,
    probabilities: torch.Tensor,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record, predicted_index, probability in zip(
        records,
        predictions.tolist(),
        probabilities.tolist(),
        strict=True,
    ):
        predicted = CATEGORIES[int(predicted_index)]
        ordered = sorted(
            (
                {
                    "category": category,
                    "display": CATEGORY_LABELS[category],
                    "probability": round(float(value), 6),
                }
                for category, value in zip(CATEGORIES, probability, strict=True)
            ),
            key=lambda item: (-item["probability"], item["category"]),
        )
        rows.append(
            {
                "photo_id": record["photo_id"],
                "sky_region": record["sky_region"],
                "pair_group_id": record["pair_group_id"],
                "confusion_pair": record["confusion_pair"],
                "actual_class": record["hidden_class"],
                "actual_display": CATEGORY_LABELS[record["hidden_class"]],
                "predicted_class": predicted,
                "predicted_display": CATEGORY_LABELS[predicted],
                "correct": predicted == record["hidden_class"],
                "disagreement_label": record["disagreement_label"],
                "disagreement_degree": record["disagreement_degree"],
                "confidence": round(float(probability[predicted_index]), 6),
                "probabilities": ordered,
            }
        )
    return rows


def write_predictions(path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            handle.write("\n")


def comparison_row(
    config_id: str,
    prefix_length: int,
    training_steps: int,
    metrics: dict[str, Any],
    base_unchanged: bool,
    anomaly_count: int,
    prefix_update_steps: int,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "config_id": config_id,
        "prefix_length": prefix_length,
        "training_steps": training_steps,
        "disagreement_accuracy": metrics["disagreement_accuracy"],
        "consistent_accuracy": metrics["consistent_accuracy"],
        "overall_accuracy": metrics["overall_accuracy"],
        "disagreement_minus_consistent_accuracy": metrics[
            "disagreement_minus_consistent_accuracy"
        ],
        "heldout_disagreement_count": metrics["disagreement_sample_count"],
        "heldout_consistent_count": metrics["consistent_sample_count"],
        "base_parameters_unchanged": base_unchanged,
        "prefix_update_steps": prefix_update_steps,
        "anomaly_count": anomaly_count,
    }
    for pair in PAIR_KEYS:
        row[f"pair_{pair}_accuracy"] = metrics["pair_metrics"][pair]["accuracy"]
        row[f"pair_{pair}_count"] = metrics["pair_metrics"][pair]["total"]
    return row


def write_metrics(path, metrics: dict[str, Any]) -> None:
    write_json(path, metrics)

