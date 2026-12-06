#!/usr/bin/env python3
"""Independent multi-label metric verifier.

This script intentionally does not import germplasm_review.metrics. It recomputes
the metrics from prediction JSON so that the pipeline's reported F1 can be
cross-checked by a separate implementation.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable


def safe_div(numerator: float, denominator: float) -> float:
    return 0.0 if denominator == 0 else float(numerator) / float(denominator)


def per_label(
    truths: list[set[str]], predictions: list[set[str]], labels: Iterable[str]
) -> list[dict]:
    results = []
    for label in labels:
        tp = sum(label in truth and label in prediction for truth, prediction in zip(truths, predictions))
        fp = sum(label not in truth and label in prediction for truth, prediction in zip(truths, predictions))
        fn = sum(label in truth and label not in prediction for truth, prediction in zip(truths, predictions))
        precision = safe_div(tp, tp + fp)
        recall = safe_div(tp, tp + fn)
        f1 = safe_div(2 * tp, 2 * tp + fp + fn)
        results.append(
            {
                "label": label,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "support": tp + fn,
                "predicted": tp + fp,
                "precision": precision,
                "recall": recall,
                "f1": f1,
            }
        )
    return results


def overall(truths: list[set[str]], predictions: list[set[str]], labels: Iterable[str]) -> dict:
    label_list = list(labels)
    rows = per_label(truths, predictions, label_list)
    tp = sum(row["tp"] for row in rows)
    fp = sum(row["fp"] for row in rows)
    fn = sum(row["fn"] for row in rows)
    sample_f1 = []
    for truth, prediction in zip(truths, predictions):
        local_tp = len(truth & prediction)
        local_fp = len(prediction - truth)
        local_fn = len(truth - prediction)
        sample_f1.append(safe_div(2 * local_tp, 2 * local_tp + local_fp + local_fn))
    return {
        "micro_precision": safe_div(tp, tp + fp),
        "micro_recall": safe_div(tp, tp + fn),
        "micro_f1": safe_div(2 * tp, 2 * tp + fp + fn),
        "macro_precision": sum(row["precision"] for row in rows) / len(rows) if rows else 0.0,
        "macro_recall": sum(row["recall"] for row in rows) / len(rows) if rows else 0.0,
        "macro_f1": sum(row["f1"] for row in rows) / len(rows) if rows else 0.0,
        "samples_f1": sum(sample_f1) / len(sample_f1) if sample_f1 else 0.0,
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def evaluate_items(items: list[dict], labels: list[str], prefix: str) -> dict:
    truths = [set(item["true_labels"]) for item in items]
    predictions = [set(item[f"{prefix}_corrected_labels"]) for item in items]
    return {
        "overall": overall(truths, predictions, labels),
        "per_label": per_label(truths, predictions, labels),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Independent multi-label metric verifier")
    parser.add_argument(
        "--predictions",
        default="artifacts/validation_predictions.json",
        help="validation predictions written by the review CLI",
    )
    parser.add_argument(
        "--report",
        default="artifacts/run_report.json",
        help="pipeline report containing threshold_comparison",
    )
    parser.add_argument(
        "--output",
        default="artifacts/independent_metrics.json",
        help="where to write independently calculated metrics",
    )
    args = parser.parse_args()

    with Path(args.predictions).open("r", encoding="utf-8") as handle:
        prediction_data = json.load(handle)
    with Path(args.report).open("r", encoding="utf-8") as handle:
        report = json.load(handle)

    labels = [str(label) for label in prediction_data["labels"]]
    items = prediction_data["items"]
    before = evaluate_items(items, labels, "before")
    after = evaluate_items(items, labels, "after")
    comparisons = {}
    for bucket, actual in (("before", before), ("after", after)):
        expected = report["threshold_comparison"][bucket]
        expected_per_label = {
            item["label"]: item
            for item in report["threshold_comparison"]["per_label"]
        }
        per_label_mismatches = []
        for row in actual["per_label"]:
            expected_row = expected_per_label.get(row["label"], {}).get(bucket, {})
            for metric in ("precision", "recall", "f1"):
                if abs(float(expected_row.get(metric, 0.0)) - float(row[metric])) >= 1e-9:
                    per_label_mismatches.append(
                        {
                            "label": row["label"],
                            "metric": metric,
                            "expected": expected_row.get(metric),
                            "recomputed": row[metric],
                        }
                    )
        comparisons[bucket] = {
            "micro_f1_expected": expected["micro_f1"],
            "micro_f1_recomputed": actual["overall"]["micro_f1"],
            "micro_f1_match": abs(expected["micro_f1"] - actual["overall"]["micro_f1"]) < 1e-9,
            "macro_f1_match": abs(expected["macro_f1"] - actual["overall"]["macro_f1"]) < 1e-9,
            "samples_f1_match": abs(expected["samples_f1"] - actual["overall"]["samples_f1"]) < 1e-9,
            "all_per_label_metrics_match": not per_label_mismatches,
            "per_label_mismatches": per_label_mismatches,
        }

    all_match = all(
        item["micro_f1_match"]
        and item["macro_f1_match"]
        and item["samples_f1_match"]
        and item["all_per_label_metrics_match"]
        for item in comparisons.values()
    )
    result = {
        "status": "ok" if all_match else "mismatch",
        "independent_implementation": True,
        "prediction_field": prediction_data.get("prediction_field", "corrected_labels"),
        "label_count": len(labels),
        "sample_count": len(items),
        "zero_division_convention": "0.0 when the corresponding denominator is zero",
        "before": before,
        "after": after,
        "comparison_with_report": comparisons,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
