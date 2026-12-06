from __future__ import annotations

from typing import Iterable


def safe_div(numerator: int | float, denominator: int | float) -> float:
    """Return 0.0 for a zero denominator; this is the project-wide convention."""
    if denominator == 0:
        return 0.0
    return float(numerator) / float(denominator)


def per_label_metrics(
    truth_sets: Iterable[set[str]], prediction_sets: Iterable[set[str]], labels: Iterable[str]
) -> list[dict]:
    truths = list(truth_sets)
    predictions = list(prediction_sets)
    result = []
    for label in labels:
        tp = sum(1 for truth, prediction in zip(truths, predictions) if label in truth and label in prediction)
        fp = sum(1 for truth, prediction in zip(truths, predictions) if label not in truth and label in prediction)
        fn = sum(1 for truth, prediction in zip(truths, predictions) if label in truth and label not in prediction)
        support = tp + fn
        predicted = tp + fp
        precision = safe_div(tp, predicted)
        recall = safe_div(tp, support)
        f1 = safe_div(2 * tp, 2 * tp + fp + fn)
        result.append(
            {
                "label": label,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "support": support,
                "predicted": predicted,
                "precision": precision,
                "recall": recall,
                "f1": f1,
            }
        )
    return result


def overall_metrics(
    truth_sets: Iterable[set[str]], prediction_sets: Iterable[set[str]], labels: Iterable[str]
) -> dict:
    truths = list(truth_sets)
    predictions = list(prediction_sets)
    label_list = list(labels)
    per_label = per_label_metrics(truths, predictions, label_list)

    tp_sum = sum(item["tp"] for item in per_label)
    fp_sum = sum(item["fp"] for item in per_label)
    fn_sum = sum(item["fn"] for item in per_label)
    micro_precision = safe_div(tp_sum, tp_sum + fp_sum)
    micro_recall = safe_div(tp_sum, tp_sum + fn_sum)
    micro_f1 = safe_div(2 * tp_sum, 2 * tp_sum + fp_sum + fn_sum)

    macro_precision = sum(item["precision"] for item in per_label) / len(per_label) if per_label else 0.0
    macro_recall = sum(item["recall"] for item in per_label) / len(per_label) if per_label else 0.0
    macro_f1 = sum(item["f1"] for item in per_label) / len(per_label) if per_label else 0.0

    sample_f1_values = []
    for truth, prediction in zip(truths, predictions):
        tp = len(truth & prediction)
        fp = len(prediction - truth)
        fn = len(truth - prediction)
        sample_f1_values.append(safe_div(2 * tp, 2 * tp + fp + fn))
    samples_f1 = sum(sample_f1_values) / len(sample_f1_values) if sample_f1_values else 0.0

    return {
        "micro_precision": micro_precision,
        "micro_recall": micro_recall,
        "micro_f1": micro_f1,
        "macro_precision": macro_precision,
        "macro_recall": macro_recall,
        "macro_f1": macro_f1,
        "samples_f1": samples_f1,
        "tp": tp_sum,
        "fp": fp_sum,
        "fn": fn_sum,
        "zero_division_convention": "0.0 when the corresponding denominator is zero",
    }


def evaluate_sets(
    truth_sets: Iterable[set[str]], prediction_sets: Iterable[set[str]], labels: Iterable[str]
) -> dict:
    label_list = list(labels)
    return {
        "labels": label_list,
        "overall": overall_metrics(truth_sets, prediction_sets, label_list),
        "per_label": per_label_metrics(truth_sets, prediction_sets, label_list),
    }
