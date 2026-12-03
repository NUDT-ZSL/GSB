from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, log_loss, recall_score

from .config import LABEL_ORDER, SEED


def build_gbdt(seed: int = SEED) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        loss="log_loss",
        learning_rate=0.08,
        max_iter=30,
        max_depth=2,
        min_samples_leaf=2,
        l2_regularization=0.5,
        early_stopping=False,
        random_state=seed,
    )


def build_logreg(seed: int = SEED) -> LogisticRegression:
    return LogisticRegression(
        C=10.0,
        max_iter=3000,
        random_state=seed,
    )


def fit_ensemble(
    X: np.ndarray,
    y: list[str] | np.ndarray,
    seed: int = SEED,
) -> dict[str, Any]:
    gbdt = build_gbdt(seed)
    logreg = build_logreg(seed)
    gbdt.fit(X, y)
    logreg.fit(X, y)
    return {"gbdt": gbdt, "logreg": logreg}


def aligned_proba(
    model: Any,
    X: np.ndarray,
    class_order: list[str] = LABEL_ORDER,
) -> np.ndarray:
    proba = model.predict_proba(X)
    classes = [str(cls) for cls in model.classes_]
    aligned = np.zeros((X.shape[0], len(class_order)), dtype=float)
    for target_index, label in enumerate(class_order):
        if label in classes:
            source_index = classes.index(label)
            aligned[:, target_index] = proba[:, source_index]
    return aligned


def ensemble_proba(
    fitted: dict[str, Any],
    X: np.ndarray,
    weights: dict[str, float],
    class_order: list[str] = LABEL_ORDER,
) -> np.ndarray:
    p_gbdt = aligned_proba(fitted["gbdt"], X, class_order)
    p_logreg = aligned_proba(fitted["logreg"], X, class_order)
    return weights["gbdt"] * p_gbdt + weights["logreg"] * p_logreg


def choose_weights_by_holdout_logloss(
    fitted: dict[str, Any],
    X_holdout: np.ndarray,
    y_holdout: list[str],
    grid_step: float = 0.05,
    weight_min: float = 0.0,
    weight_max: float = 1.0,
) -> tuple[dict[str, float], list[dict[str, float | int]]]:
    p_gbdt = aligned_proba(fitted["gbdt"], X_holdout)
    p_logreg = aligned_proba(fitted["logreg"], X_holdout)
    grid = np.arange(0.0, 1.0 + grid_step / 2.0, grid_step)
    rows: list[dict[str, float | int]] = []
    best: dict[str, float] | None = None
    best_key: tuple[float, float] | None = None

    for weight_gbdt in grid:
        weight_gbdt = round(float(weight_gbdt), 4)
        if weight_gbdt < weight_min - 1e-12 or weight_gbdt > weight_max + 1e-12:
            continue
        weight_logreg = round(1.0 - weight_gbdt, 4)
        probability = weight_gbdt * p_gbdt + weight_logreg * p_logreg
        loss = aligned_log_loss(y_holdout, probability, LABEL_ORDER)
        predictions = [LABEL_ORDER[int(idx)] for idx in np.argmax(probability, axis=1)]
        accuracy = float(np.mean(np.array(predictions) == np.array(y_holdout)))
        row = {
            "weight_gbdt": weight_gbdt,
            "weight_logreg": weight_logreg,
            "holdout_log_loss": loss,
            "holdout_accuracy": accuracy,
        }
        rows.append(row)
        key = (loss, abs(weight_gbdt - 0.5))
        if best_key is None or key < best_key:
            best_key = key
            best = {"gbdt": weight_gbdt, "logreg": weight_logreg}

    assert best is not None
    return best, rows


def evaluate_predictions(
    records: list[dict[str, Any]],
    probability: np.ndarray,
    class_order: list[str] = LABEL_ORDER,
) -> dict[str, Any]:
    y_true = [record["label"] for record in records]
    y_pred = [class_order[int(idx)] for idx in np.argmax(probability, axis=1)]
    matrix = confusion_matrix(y_true, y_pred, labels=class_order)
    recalls = recall_score(
        y_true,
        y_pred,
        labels=class_order,
        average=None,
        zero_division=0,
    )
    per_page = []
    for record, true_label, predicted_label, row_prob in zip(records, y_true, y_pred, probability):
        per_page.append(
            {
                "page_id": record["page_id"],
                "source_id": record["source_id"],
                "source_name": record["source_name"],
                "true_label": true_label,
                "predicted_label": predicted_label,
                "prediction_correct": bool(true_label == predicted_label),
                "confidence": float(np.max(row_prob)),
                "probabilities": {
                    label: round(float(value), 6) for label, value in zip(class_order, row_prob)
                },
            }
        )
    return {
        "class_order": class_order,
        "per_page": per_page,
        "labels": class_order,
        "confusion_matrix": matrix.tolist(),
        "confusion_matrix_rows_true": class_order,
        "confusion_matrix_columns_predicted": class_order,
        "recall_by_class": {
            label: round(float(value), 6) for label, value in zip(class_order, recalls)
        },
        "macro_recall": float(np.mean(recalls)),
        "accuracy": float(np.mean(np.array(y_true) == np.array(y_pred))),
        "log_loss": aligned_log_loss(y_true, probability, class_order),
    }


def probability_for_page(
    probability: np.ndarray,
    records: list[dict[str, Any]],
    page_id: str,
    class_order: list[str] = LABEL_ORDER,
) -> dict[str, float]:
    for record, row in zip(records, probability):
        if record["page_id"] == page_id:
            return {label: float(value) for label, value in zip(class_order, row)}
    raise KeyError(f"page {page_id} not found")


def aligned_log_loss(
    y_true: list[str] | np.ndarray,
    probability: np.ndarray,
    class_order: list[str] = LABEL_ORDER,
) -> float:
    """Compute log loss for probability columns stored in a custom class order."""
    sorted_order = sorted(class_order)
    sorted_indices = [class_order.index(label) for label in sorted_order]
    sorted_probability = probability[:, sorted_indices]
    return float(log_loss(y_true, sorted_probability, labels=sorted_order))
