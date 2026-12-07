"""Shared split, LR/GBDT training, probability fusion and metric reporting."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    confusion_matrix,
    f1_score,
    precision_recall_fscore_support,
    recall_score,
)
from sklearn.model_selection import train_test_split

from .config import PipelineConfig


def make_stratified_split(y: np.ndarray, config: PipelineConfig) -> tuple[np.ndarray, np.ndarray]:
    indices = np.arange(len(y))
    train_index, val_index = train_test_split(
        indices,
        test_size=config.test_size,
        random_state=config.seed,
        stratify=y,
        shuffle=True,
    )
    return np.sort(train_index), np.sort(val_index)


def _fit_models(
    x_train: np.ndarray, y_train: np.ndarray, config: PipelineConfig
) -> tuple[LogisticRegression, HistGradientBoostingClassifier]:
    classes = np.unique(y_train)
    class_counts = np.bincount(np.searchsorted(classes, y_train), minlength=len(classes))
    balanced_weight = len(y_train) / (len(classes) * class_counts)
    weight_by_class = dict(zip(classes.tolist(), balanced_weight))
    sample_weight = np.array([weight_by_class[label] for label in y_train])

    logistic = LogisticRegression(
        max_iter=2000,
        C=1.0,
        solver="lbfgs",
        random_state=config.seed,
        class_weight="balanced",
    )
    gradient_boosting = HistGradientBoostingClassifier(
        loss="log_loss",
        learning_rate=0.08,
        max_iter=300,
        max_leaf_nodes=15,
        min_samples_leaf=12,
        l2_regularization=1.0,
        random_state=config.seed,
    )
    logistic.fit(x_train, y_train)
    gradient_boosting.fit(x_train, y_train, sample_weight=sample_weight)
    return logistic, gradient_boosting


def _class_order(y: np.ndarray) -> list:
    return sorted(np.unique(y).tolist())


def _metrics(y_true: np.ndarray, y_pred: np.ndarray, labels: list) -> dict:
    recalls = recall_score(
        y_true, y_pred, labels=labels, average=None, zero_division=0
    )
    macro_f1 = f1_score(y_true, y_pred, average="macro", zero_division=0)
    return {
        "macro_f1": float(macro_f1),
        "per_class_recall": {
            str(label): float(value) for label, value in zip(labels, recalls)
        },
    }


def _fuse(prob_lr: np.ndarray, prob_gbt: np.ndarray, weight_lr: float) -> np.ndarray:
    return weight_lr * prob_lr + (1.0 - weight_lr) * prob_gbt


def _search_weight(
    prob_lr: np.ndarray,
    prob_gbt: np.ndarray,
    y_true: np.ndarray,
    labels: list,
) -> tuple[float, pd.DataFrame]:
    grid = np.round(np.arange(0.0, 1.0001, 0.05), 2)
    rows = []
    best_weight = 1.0
    best_f1 = -1.0
    for weight in grid:
        fused = _fuse(prob_lr, prob_gbt, float(weight))
        pred = labels[np.argmax(fused, axis=1)] if isinstance(labels, np.ndarray) else np.asarray(labels)[np.argmax(fused, axis=1)]
        macro_f1 = f1_score(y_true, pred, average="macro", labels=labels, zero_division=0)
        rows.append({"weight_logistic_regression": float(weight), "macro_f1": round(float(macro_f1), 6)})
        if macro_f1 > best_f1 + 1e-12:
            best_f1 = float(macro_f1)
            best_weight = float(weight)
    return best_weight, pd.DataFrame(rows)


def train_evaluate(
    scores_full: np.ndarray,
    y: np.ndarray,
    train_index: np.ndarray,
    val_index: np.ndarray,
    config: PipelineConfig,
    target_name: str,
) -> dict:
    """Train both models on one low-rank split and evaluate their fusion."""

    labels = _class_order(y)
    x_train = scores_full[train_index]
    x_val = scores_full[val_index]
    y_train = y[train_index]
    y_val = y[val_index]

    logistic, gradient_boosting = _fit_models(x_train, y_train, config)
    prob_lr = logistic.predict_proba(x_val)
    prob_gbt = gradient_boosting.predict_proba(x_val)

    # Both classifiers expose labels_ in the same sorted order used above.
    assert logistic.classes_.tolist() == labels
    assert gradient_boosting.classes_.tolist() == labels

    best_weight, weight_audit = _search_weight(prob_lr, prob_gbt, y_val, labels)
    fused_prob = _fuse(prob_lr, prob_gbt, best_weight)

    pred_lr = logistic.classes_[np.argmax(prob_lr, axis=1)]
    pred_gbt = gradient_boosting.classes_[np.argmax(prob_gbt, axis=1)]
    pred_fused = np.asarray(labels)[np.argmax(fused_prob, axis=1)]

    metric_rows = []
    predictions = {
        "logistic_regression": pred_lr,
        "gradient_boosting": pred_gbt,
        "fused": pred_fused,
    }
    for model_name, pred in predictions.items():
        metrics = _metrics(y_val, pred, labels)
        row = {
            "target": target_name,
            "model": model_name,
            "macro_f1": round(metrics["macro_f1"], 6),
        }
        for label in labels:
            row[f"recall_{label}"] = round(metrics["per_class_recall"][str(label)], 6)
        metric_rows.append(row)

    confusion = pd.DataFrame(
        confusion_matrix(y_val, pred_fused, labels=labels),
        index=pd.Index(labels, name="true_label"),
        columns=pd.Index(labels, name="predicted_label"),
    ).reset_index()

    return {
        "target_name": target_name,
        "labels": labels,
        "logistic": logistic,
        "gradient_boosting": gradient_boosting,
        "weight_lr": best_weight,
        "weight_audit": weight_audit,
        "prob_lr": prob_lr,
        "prob_gbt": prob_gbt,
        "fused_prob": fused_prob,
        "pred_lr": pred_lr,
        "pred_gbt": pred_gbt,
        "pred_fused": pred_fused,
        "y_val": y_val,
        "metrics": pd.DataFrame(metric_rows),
        "confusion": confusion,
        "val_index": val_index,
    }


def binary_classification_metrics(
    y_true: np.ndarray, y_pred: np.ndarray
) -> dict:
    precision, recall, f1, _ = precision_recall_fscore_support(
        y_true, y_pred, average="binary", zero_division=0
    )
    return {
        "precision": round(float(precision), 6),
        "recall": round(float(recall), 6),
        "f1": round(float(f1), 6),
    }
