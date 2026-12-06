from __future__ import annotations

import hashlib
import json
import random
from collections import Counter
from typing import Sequence

from .metrics import per_label_metrics, safe_div


BASE_THRESHOLD = 0.5
LOW_FREQUENCY_CANDIDATES = [round(0.10 + 0.05 * index, 2) for index in range(13)]
HIGH_FREQUENCY_CANDIDATES = [round(0.20 + 0.05 * index, 2) for index in range(13)]
SELECTION_RULE = (
    "maximize validation F1; tie-break by precision, then recall, then threshold closest to 0.50, "
    "then the larger threshold"
)


def stratified_split_by_label_frequency(
    applications: Sequence[dict], validation_ratio: float = 0.25, seed: int = 42
) -> tuple[list[dict], list[dict], dict]:
    if len(applications) < 2:
        return list(applications), [], {
            "method": "iterative label-frequency stratification",
            "fallback": "dataset too small for a validation split",
            "train_samples": len(applications),
            "validation_samples": 0,
        }

    count = len(applications)
    validation_size = max(1, min(count - 1, int(round(count * validation_ratio))))
    frequencies = Counter(label for app in applications for label in app["labels"])
    target_by_label: dict[str, int] = {}
    for label, frequency in frequencies.items():
        if frequency >= 2:
            target_by_label[label] = max(1, min(frequency - 1, int(round(frequency * validation_ratio))))

    order = sorted(
        range(count),
        key=lambda index: (
            min((frequencies[label] for label in applications[index]["labels"]), default=count + 1),
            -len(applications[index]["labels"]),
            applications[index]["id"],
        ),
    )
    rng = random.Random(seed)
    selected: set[int] = set()
    validation_counts: Counter[str] = Counter()
    singleton = {label for label, frequency in frequencies.items() if frequency == 1}

    def can_select(index: int) -> bool:
        app_labels = applications[index]["labels"]
        for label in app_labels:
            if label in singleton and any(label in applications[chosen]["labels"] for chosen in selected):
                continue
            if validation_counts[label] >= frequencies[label] - 1:
                return False
        return True

    for index in order:
        if len(selected) >= validation_size:
            break
        app_labels = applications[index]["labels"]
        helps = any(
            label in target_by_label
            and validation_counts[label] < target_by_label[label]
            for label in app_labels
        )
        if helps and can_select(index):
            selected.add(index)
            validation_counts.update(app_labels)

    if len(selected) < validation_size:
        fill_order = list(range(count))
        rng.shuffle(fill_order)
        for index in fill_order:
            if len(selected) >= validation_size:
                break
            if index in selected:
                continue
            if can_select(index):
                selected.add(index)
                validation_counts.update(applications[index]["labels"])
        for index in fill_order:
            if len(selected) >= validation_size:
                break
            if index not in selected:
                selected.add(index)
                validation_counts.update(applications[index]["labels"])

    if len(selected) >= count:
        selected.remove(order[-1])

    train = [app for index, app in enumerate(applications) if index not in selected]
    validation = [app for index, app in enumerate(applications) if index in selected]
    return train, validation, {
        "method": "iterative label-frequency stratification",
        "seed": seed,
        "validation_ratio": validation_ratio,
        "train_samples": len(train),
        "validation_samples": len(validation),
        "label_frequency_train": dict(sorted(Counter(
            label for app in train for label in app["labels"]
        ).items())),
        "label_frequency_validation": dict(sorted(validation_counts.items())),
    }


def frequency_buckets(labels: Sequence[str], label_sets: Sequence[set[str]]) -> dict:
    frequencies = Counter(label for label_set in label_sets for label in label_set)
    values = [frequencies[label] for label in labels]
    sorted_values = sorted(values)
    median = 0
    if sorted_values:
        middle = (len(sorted_values) - 1) // 2
        median = sorted_values[middle]
    low = [label for label in labels if frequencies[label] <= median]
    high = [label for label in labels if frequencies[label] > median]
    return {
        "split_rule": "low if training support <= lower median label support; otherwise high",
        "median_training_support": median,
        "frequency_by_label": {label: frequencies[label] for label in labels},
        "low_frequency_labels": low,
        "high_frequency_labels": high,
        "low_frequency_candidates": LOW_FREQUENCY_CANDIDATES,
        "high_frequency_candidates": HIGH_FREQUENCY_CANDIDATES,
    }


def _metric_for_threshold(
    label: str, threshold: float, probabilities: Sequence[dict[str, float]], truth_sets: Sequence[set[str]]
) -> tuple[float, float, float]:
    predictions = [{label} if probabilities[row].get(label, 0.0) >= threshold else set()
                   for row in range(len(probabilities))]
    item = per_label_metrics(truth_sets, predictions, [label])[0]
    return item["f1"], item["precision"], item["recall"]


def select_thresholds(
    labels: Sequence[str],
    probabilities: Sequence[dict[str, float]],
    truth_sets: Sequence[set[str]],
    seed: int = 42,
    frequency_sets: Sequence[set[str]] | None = None,
) -> tuple[dict[str, float], dict]:
    buckets = frequency_buckets(labels, frequency_sets if frequency_sets is not None else truth_sets)
    thresholds: dict[str, float] = {}
    decisions = []
    for label in labels:
        candidates = (
            LOW_FREQUENCY_CANDIDATES
            if label in buckets["low_frequency_labels"]
            else HIGH_FREQUENCY_CANDIDATES
        )
        scored = []
        for threshold in candidates:
            f1, precision, recall = _metric_for_threshold(label, threshold, probabilities, truth_sets)
            tie_break = (
                f1,
                precision,
                recall,
                -abs(threshold - BASE_THRESHOLD),
                threshold,
            )
            scored.append((tie_break, threshold, f1, precision, recall))
        best = max(scored, key=lambda item: item[0])
        thresholds[label] = best[1]
        decisions.append(
            {
                "label": label,
                "frequency_bucket": "low" if label in buckets["low_frequency_labels"] else "high",
                "candidate_thresholds": candidates,
                "selected_threshold": best[1],
                "selection_rule": SELECTION_RULE,
                "validation_f1_at_selected": best[2],
                "validation_precision_at_selected": best[3],
                "validation_recall_at_selected": best[4],
                "candidate_results": [
                    {
                        "threshold": threshold,
                        "f1": f1,
                        "precision": precision,
                        "recall": recall,
                    }
                    for _, threshold, f1, precision, recall in scored
                ],
            }
        )
    signature = {
        "base": BASE_THRESHOLD,
        "thresholds": {label: thresholds[label] for label in sorted(thresholds)},
        "low_candidates": LOW_FREQUENCY_CANDIDATES,
        "high_candidates": HIGH_FREQUENCY_CANDIDATES,
        "seed": seed,
        "selection_rule": SELECTION_RULE,
    }
    version = "thr-" + hashlib.sha256(
        json.dumps(signature, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    return thresholds, {
        "version": version,
        "base_threshold": BASE_THRESHOLD,
        "selection_rule": SELECTION_RULE,
        "candidate_policy": buckets,
        "decisions": decisions,
    }


def compare_thresholds(
    labels: Sequence[str],
    probabilities: Sequence[dict[str, float]],
    truth_sets: Sequence[set[str]],
    selected: dict[str, float],
    label_frequency: dict[str, int],
) -> dict:
    before_predictions = [
        {label for label in labels if probabilities[row].get(label, 0.0) >= BASE_THRESHOLD}
        for row in range(len(probabilities))
    ]
    after_predictions = [
        {label for label in labels if probabilities[row].get(label, 0.0) >= selected[label]}
        for row in range(len(probabilities))
    ]
    before = {}
    after = {}
    for label in labels:
        before_item = per_label_metrics(truth_sets, before_predictions, [label])[0]
        after_item = per_label_metrics(truth_sets, after_predictions, [label])[0]
        before[label] = before_item
        after[label] = after_item
    return {
        "evaluation_basis": "hierarchy-corrected predictions",
        "zero_division_convention": "precision=0.0 when no prediction; recall=0.0 when no truth; F1=0.0 when denominator is zero",
        "before_thresholds": {label: BASE_THRESHOLD for label in labels},
        "after_thresholds": {label: selected[label] for label in labels},
        "per_label": [
            {
                "label": label,
                "training_support": label_frequency.get(label, 0),
                "before": {
                    key: before[label][key]
                    for key in ("precision", "recall", "f1", "support", "predicted", "tp", "fp", "fn")
                },
                "after": {
                    key: after[label][key]
                    for key in ("precision", "recall", "f1", "support", "predicted", "tp", "fp", "fn")
                },
                "delta_f1": after[label]["f1"] - before[label]["f1"],
            }
            for label in labels
        ],
        "before_predictions": before_predictions,
        "after_predictions": after_predictions,
    }
