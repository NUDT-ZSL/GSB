from __future__ import annotations

import resource
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

import numpy as np

from .config import LABELS, LABEL_CN


def confusion_matrix(y_true: Sequence[int], y_pred: Sequence[int], n_classes: int = 3) -> np.ndarray:
    y_true_arr = np.asarray(y_true, dtype=int)
    y_pred_arr = np.asarray(y_pred, dtype=int)
    matrix = np.zeros((n_classes, n_classes), dtype=np.int64)
    for true_code, pred_code in zip(y_true_arr, y_pred_arr):
        matrix[int(true_code), int(pred_code)] += 1
    return matrix


def classification_metrics(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    labels: Sequence[str] = LABELS,
) -> dict[str, Any]:
    matrix = confusion_matrix(y_true, y_pred, len(labels))
    per_class: dict[str, dict[str, float | int]] = {}
    recalls: list[float] = []
    f1s: list[float] = []
    for code, label in enumerate(labels):
        tp = int(matrix[code, code])
        support = int(matrix[code, :].sum())
        predicted = int(matrix[:, code].sum())
        precision = tp / predicted if predicted else 0.0
        recall = tp / support if support else 0.0
        f1 = 2.0 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {
            "label_cn": LABEL_CN.get(label, label),
            "support": support,
            "precision": float(precision),
            "recall": float(recall),
            "f1": float(f1),
            "true_positive": tp,
            "false_negative": int(support - tp),
            "false_positive": int(predicted - tp),
        }
        recalls.append(float(recall))
        f1s.append(float(f1))

    total = int(matrix.sum())
    correct = int(np.trace(matrix))
    heavy_code = list(labels).index("heavy")
    heavy_false_negatives = int(matrix[heavy_code, :].sum() - matrix[heavy_code, heavy_code])
    heavy_to_good = int(matrix[heavy_code, list(labels).index("good")])
    heavy_to_light = int(matrix[heavy_code, list(labels).index("light")])

    return {
        "n": total,
        "accuracy": float(correct / total) if total else 0.0,
        "macro_precision": float(np.mean([per_class[label]["precision"] for label in labels])),
        "macro_recall": float(np.mean(recalls)),
        "macro_f1": float(np.mean(f1s)),
        "min_class_recall": float(min(recalls)) if recalls else 0.0,
        "heavy_recall": recalls[heavy_code] if recalls else 0.0,
        "heavy_false_negative_count": heavy_false_negatives,
        "heavy_to_good_count": heavy_to_good,
        "heavy_to_light_count": heavy_to_light,
        "per_class": per_class,
        "confusion": matrix.tolist(),
        "labels": list(labels),
    }


def metric_pass(metrics: dict[str, Any], limits: dict[str, float]) -> dict[str, bool]:
    checks = {}
    for key, limit in limits.items():
        if key == "source_target_macro_gap":
            continue
        checks[key] = bool(metrics.get(key, 0.0) >= limit)
    return checks


def format_confusion_csv_rows(
    station_id: str,
    regime: str,
    metrics: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    labels = metrics["labels"]
    matrix = metrics["confusion"]
    for true_code, true_label in enumerate(labels):
        for pred_code, pred_label in enumerate(labels):
            rows.append(
                {
                    "station_id": station_id,
                    "regime": regime,
                    "true_label": true_label,
                    "true_label_cn": LABEL_CN[true_label],
                    "predicted_label": pred_label,
                    "predicted_label_cn": LABEL_CN[pred_label],
                    "count": int(matrix[true_code][pred_code]),
                    "is_diagonal": bool(true_code == pred_code),
                }
            )
    return rows


@dataclass
class ResourceMeter:
    started_at: float = field(default_factory=time.perf_counter)

    def elapsed_seconds(self) -> float:
        return time.perf_counter() - self.started_at

    @staticmethod
    def peak_rss_mib() -> float:
        kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return float(kib) / 1024.0

    def report(self) -> dict[str, float]:
        return {
            "elapsed_seconds": round(self.elapsed_seconds(), 3),
            "peak_rss_mib": round(self.peak_rss_mib(), 2),
            "peak_rss_source": "resource.getrusage(RUSAGE_SELF).ru_maxrss",
        }


def percentile(values: Iterable[float], q: float) -> float:
    arr = np.asarray(list(values), dtype=float)
    if arr.size == 0:
        return float("nan")
    return float(np.percentile(arr, q))
