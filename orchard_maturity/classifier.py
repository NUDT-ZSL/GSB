"""种子分类器与伪标签增强分类器（标准化 + 多项式逻辑回归）。"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


def build_classifier(cfg: dict[str, Any]) -> Pipeline:
    clf_cfg = cfg["classifier"]
    logistic = LogisticRegression(
        C=float(clf_cfg["C"]),
        max_iter=int(clf_cfg["max_iter"]),
        random_state=int(clf_cfg["random_state"]),
    )
    return Pipeline([
        ("standardize", StandardScaler()),
        ("logreg", logistic),
    ])


def train_classifier(
    features: np.ndarray,
    labels: np.ndarray,
    cfg: dict[str, Any],
) -> Pipeline:
    classifier = build_classifier(cfg)
    classifier.fit(features, labels.astype(int))
    return classifier


def class_probabilities(classifier: Pipeline, features: np.ndarray,
                        n_classes: int) -> np.ndarray:
    """返回形状 (n, n_classes) 的概率矩阵，缺失类别列补零。"""
    proba = classifier.predict_proba(features)
    classes = [int(c) for c in classifier.named_steps["logreg"].classes_]
    aligned = np.zeros((features.shape[0], n_classes), dtype=float)
    for col, cls in enumerate(classes):
        aligned[:, cls] = proba[:, col]
    row_sum = aligned.sum(axis=1, keepdims=True)
    row_sum[row_sum == 0] = 1.0
    return aligned / row_sum


def classifier_params(classifier: Pipeline, train_indices: np.ndarray,
                      train_labels: np.ndarray, cfg: dict[str, Any]) -> dict[str, Any]:
    logreg = classifier.named_steps["logreg"]
    scaler = classifier.named_steps["standardize"]
    class_counts = {
        cfg["generator"]["class_names"][int(cls)]: int((train_labels == int(cls)).sum())
        for cls in range(len(cfg["generator"]["class_names"]))
    }
    return {
        "type": cfg["classifier"]["type"],
        "hyperparameters": {
            "C": float(logreg.C),
            "max_iter": int(logreg.max_iter),
            "random_state": int(logreg.random_state),
            "solver": str(logreg.solver),
            "penalty": str(logreg.penalty),
        },
        "classes": [int(c) for c in logreg.classes_],
        "coefficients": np.asarray(logreg.coef_).tolist(),
        "intercept": np.asarray(logreg.intercept_).tolist(),
        "scaler_mean": [float(v) for v in scaler.mean_],
        "scaler_scale": [float(v) for v in scaler.scale_],
        "n_train": int(train_indices.shape[0]),
        "train_class_counts": class_counts,
        "train_indices": [int(i) for i in train_indices],
    }


def accuracy_on(classifier: Pipeline, features: np.ndarray, labels: np.ndarray) -> float:
    predictions = classifier.predict(features).astype(int)
    return float(np.mean(predictions == labels.astype(int)))
