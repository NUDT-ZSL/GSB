"""需求 4/5：裁剪权重上重训练分类器、阈值校准与迁移前后指标。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import RandomForestClassifier

from . import config as C


def make_classifier(seed: int = C.SEED) -> RandomForestClassifier:
    """主流程分类器：确定性随机森林（权重通过 sample_weight 注入）。"""
    return RandomForestClassifier(
        n_estimators=400,
        min_samples_leaf=2,
        max_features="sqrt",
        class_weight=None,
        random_state=seed,
        n_jobs=-1,
    )


def fit_classifier(X: np.ndarray, y: np.ndarray, sample_weight: np.ndarray | None = None,
                   seed: int = C.SEED) -> RandomForestClassifier:
    model = make_classifier(seed=seed)
    if sample_weight is None:
        model.fit(X, y)
    else:
        model.fit(X, y, sample_weight=np.asarray(sample_weight, dtype=float))
    return model


def positive_scores(model, X: np.ndarray) -> np.ndarray:
    return model.predict_proba(X)[:, 1]


@dataclass
class ThresholdChoice:
    threshold: float
    rule: str
    recall: float
    precision: float
    fpr: float
    youden_threshold: float
    youden_j: float
    f1: float
    recall95_threshold: float
    recall95_recall: float
    f1_threshold: float
    recall_floor_threshold: float


RECALL_FLOOR = 0.85


def _threshold_table(y_true: np.ndarray, scores: np.ndarray) -> list[dict]:
    y_true = np.asarray(y_true)
    scores = np.asarray(scores, dtype=float)
    candidates = np.unique(scores)
    n_pos = max(int(y_true.sum()), 1)
    n_neg = max(int((1 - y_true).sum()), 1)
    table = []
    for thr in candidates:
        pred = (scores >= thr).astype(int)
        tp = int(((pred == 1) & (y_true == 1)).sum())
        fp = int(((pred == 1) & (y_true == 0)).sum())
        fn = int(((pred == 0) & (y_true == 1)).sum())
        tn = int(((pred == 0) & (y_true == 0)).sum())
        recall = tp / n_pos
        precision = tp / max(tp + fp, 1)
        fpr = fp / n_neg
        f1 = 2 * precision * recall / max(precision + recall, 1e-12)
        table.append({"threshold": float(thr), "recall": recall, "precision": precision,
                      "fpr": fpr, "f1": f1, "youden_j": recall - fpr})
    return table


def choose_threshold(y_true: np.ndarray, scores: np.ndarray,
                     policy: str = "f1",
                     recall_target: float = C.CALIB_RECALL_TARGET) -> ThresholdChoice:
    """校准判定阈值，默认 f1（F1 最大、并列取更高阈值）。

    另提供 recall_floor（召回 ≥0.85 约束下 F1 最大，贴合漏检代价高）、
    youden、recall（召回 ≥0.95 下精确率最高，最保守）三种对照策略；
    各策略阈值与指标全部返回，供校准集漏检/误判对照与复核。
    """
    table = _threshold_table(y_true, scores)
    f1_best = max(table, key=lambda r: (r["f1"], r["threshold"]))
    youden_best = max(table, key=lambda r: (r["youden_j"], r["threshold"]))
    feasible = [r for r in table if r["recall"] >= recall_target - 1e-12]
    recall_best = (max(feasible, key=lambda r: (r["precision"], r["threshold"]))
                   if feasible else youden_best)
    floor_feasible = [r for r in table if r["recall"] >= RECALL_FLOOR - 1e-12]
    recall_floor_best = (max(floor_feasible, key=lambda r: (r["f1"], r["threshold"]))
                         if floor_feasible else f1_best)
    chosen = {"recall_floor": recall_floor_best, "f1": f1_best,
              "youden": youden_best, "recall": recall_best}[policy]
    return ThresholdChoice(
        threshold=float(chosen["threshold"]),
        rule=f"calibrated_{policy}",
        recall=float(chosen["recall"]),
        precision=float(chosen["precision"]),
        fpr=float(chosen["fpr"]),
        f1=float(chosen["f1"]),
        f1_threshold=float(f1_best["threshold"]),
        recall_floor_threshold=float(recall_floor_best["threshold"]),
        youden_threshold=float(youden_best["threshold"]),
        youden_j=float(youden_best["youden_j"]),
        recall95_threshold=float(recall_best["threshold"]),
        recall95_recall=float(recall_best["recall"]),
    )


def classification_metrics(y_true: np.ndarray, scores: np.ndarray, threshold: float) -> dict:
    y_true = np.asarray(y_true).astype(int)
    scores = np.asarray(scores, dtype=float)
    pred = (scores >= threshold).astype(int)
    tp = int(((pred == 1) & (y_true == 1)).sum())
    fp = int(((pred == 1) & (y_true == 0)).sum())
    fn = int(((pred == 0) & (y_true == 1)).sum())
    tn = int(((pred == 0) & (y_true == 0)).sum())
    n = y_true.size
    n_pos = int(y_true.sum())
    n_neg = n - n_pos
    recall = tp / max(n_pos, 1)
    miss_rate = fn / max(n_pos, 1)
    fpr = fp / max(n_neg, 1)
    specificity = tn / max(n_neg, 1)
    precision = tp / max(tp + fp, 1)
    accuracy = (tp + tn) / max(n, 1)
    f1 = 2 * precision * recall / max(precision + recall, 1e-12)
    return {
        "threshold": round(float(threshold), 6),
        "accuracy": round(accuracy, 5),
        "precision": round(precision, 5),
        "recall": round(recall, 5),
        "miss_rate": round(miss_rate, 5),
        "false_alarm_rate": round(fpr, 5),
        "specificity": round(specificity, 5),
        "f1": round(f1, 5),
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "n": n, "n_positive": n_pos, "n_negative": n_neg,
        "predicted_positive": int(pred.sum()),
    }


def feature_importance_map(model, feature_names: list[str]) -> dict[str, float]:
    importances = getattr(model, "feature_importances_", None)
    if importances is None:
        return {name: 0.0 for name in feature_names}
    return {name: float(imp) for name, imp in zip(feature_names, importances)}
