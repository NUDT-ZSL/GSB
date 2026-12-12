from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np


def confusion_matrix(y_true: np.ndarray, y_pred: np.ndarray, num_classes: int) -> np.ndarray:
    matrix = np.zeros((num_classes, num_classes), dtype=np.int64)
    np.add.at(matrix, (y_true, y_pred), 1)
    return matrix


@dataclass
class ClassificationSummary:
    confusion: np.ndarray
    per_class: list[dict[str, Any]]
    macro_f1: float
    accuracy: float
    min_class_recall: float
    min_class: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "accuracy": self.accuracy,
            "macro_f1": self.macro_f1,
            "min_class_recall": self.min_class_recall,
            "min_class": self.min_class,
            "per_class": self.per_class,
            "support": self.confusion.sum(axis=1).tolist(),
            "predicted": self.confusion.sum(axis=0).tolist(),
        }


def summarize_confusion(matrix: np.ndarray) -> ClassificationSummary:
    matrix = np.asarray(matrix, dtype=np.int64)
    support = matrix.sum(axis=1)
    predicted = matrix.sum(axis=0)
    true_positive = np.diag(matrix)
    recall = np.divide(
        true_positive,
        support,
        out=np.zeros_like(true_positive, dtype=np.float64),
        where=support > 0,
    )
    precision = np.divide(
        true_positive,
        predicted,
        out=np.zeros_like(true_positive, dtype=np.float64),
        where=predicted > 0,
    )
    f1 = np.divide(
        2.0 * precision * recall,
        precision + recall,
        out=np.zeros_like(recall),
        where=(precision + recall) > 0,
    )
    present = np.flatnonzero(support > 0)
    per_class = []
    for cls in range(matrix.shape[0]):
        per_class.append(
            {
                "class": cls,
                "support": int(support[cls]),
                "predicted": int(predicted[cls]),
                "true_positive": int(true_positive[cls]),
                "precision": float(precision[cls]),
                "recall": float(recall[cls]),
                "f1": float(f1[cls]),
            }
        )
    macro_f1 = float(f1[present].mean()) if present.size else 0.0
    min_class = int(present[np.argmin(recall[present])]) if present.size else None
    return ClassificationSummary(
        confusion=matrix,
        per_class=per_class,
        macro_f1=macro_f1,
        accuracy=float(true_positive.sum() / max(1, matrix.sum())),
        min_class_recall=float(recall[present].min()) if present.size else 0.0,
        min_class=min_class,
    )


def state_confusions(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    state: np.ndarray,
    num_classes: int,
) -> dict[str, np.ndarray]:
    result: dict[str, np.ndarray] = {}
    for value in np.unique(state):
        mask = state == value
        result[str(int(value))] = confusion_matrix(y_true[mask], y_pred[mask], num_classes)
    return result


def write_metrics_bundle(
    out_dir: str | Path,
    y_true: np.ndarray,
    y_pred: np.ndarray,
    state: np.ndarray,
    num_classes: int,
    class_names: Iterable[str] | None = None,
) -> ClassificationSummary:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    matrix = confusion_matrix(y_true, y_pred, num_classes)
    summary = summarize_confusion(matrix)
    states = state_confusions(y_true, y_pred, state, num_classes)
    names = list(class_names) if class_names is not None else [f"class_{i}" for i in range(num_classes)]

    np.savetxt(
        out_dir / "confusion_matrix.csv",
        matrix,
        delimiter=",",
        fmt="%d",
        header=",".join(names),
        comments="",
    )
    with (out_dir / "per_class.csv").open("w", encoding="utf-8", newline="") as handle:
        import csv

        writer = csv.writer(handle)
        writer.writerow(["class", "support", "predicted", "true_positive", "precision", "recall", "f1"])
        for row in summary.per_class:
            writer.writerow(
                [
                    names[row["class"]],
                    row["support"],
                    row["predicted"],
                    row["true_positive"],
                    f"{row['precision']:.8f}",
                    f"{row['recall']:.8f}",
                    f"{row['f1']:.8f}",
                ]
            )

    np.savez(
        out_dir / "state_confusion.npz",
        **{f"state_{key}": value for key, value in states.items()},
    )
    with (out_dir / "state_confusion_long.csv").open("w", encoding="utf-8", newline="") as handle:
        import csv

        writer = csv.writer(handle)
        writer.writerow(["state", "true_class", "predicted_class", "count"])
        for state_key, state_matrix in states.items():
            for true_class in range(num_classes):
                for predicted_class in range(num_classes):
                    writer.writerow(
                        [
                            state_key,
                            names[true_class],
                            names[predicted_class],
                            int(state_matrix[true_class, predicted_class]),
                        ]
                    )
    state_summary: dict[str, Any] = {}
    for key, value in states.items():
        state_summary[key] = summarize_confusion(value).to_dict()

    payload = summary.to_dict()
    payload["classes"] = names
    payload["state_confusion"] = state_summary
    payload["state_support"] = {
        key: int(value.sum()) for key, value in states.items()
    }
    with (out_dir / "metrics.json").open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    return summary


def format_report(summary: ClassificationSummary, names: Mapping[int, str] | None = None) -> str:
    lines = [
        f"accuracy={summary.accuracy:.4f} macro_f1={summary.macro_f1:.4f} "
        f"min_recall={summary.min_class_recall:.4f} (class {summary.min_class})",
        "class support precision recall f1",
    ]
    for row in summary.per_class:
        name = names.get(row["class"], str(row["class"])) if names else str(row["class"])
        lines.append(
            f"{name:>10s} {row['support']:6d} {row['precision']:.4f} "
            f"{row['recall']:.4f} {row['f1']:.4f}"
        )
    return "\n".join(lines)
