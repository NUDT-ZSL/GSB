"""异常概率模型：分层留出、随机森林概率输出与留出集证据。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score, roc_curve

from . import config

HIST_BINS = np.linspace(0.0, 1.0, 11)


@dataclass
class ModelArtifacts:
    model: RandomForestClassifier
    train_idx: np.ndarray
    test_idx: np.ndarray
    raw_prob: np.ndarray
    train_auc: float
    test_auc: float
    roc: dict
    histogram: dict


def split_holdout(labels: np.ndarray, confirmed: np.ndarray,
                  test_size: float = 0.40) -> tuple[np.ndarray, np.ndarray]:
    """分层留出：人工确认样本全部进训练集，其余按标签分层随机划分。"""
    rng = np.random.default_rng(config.SEED)
    train_idx, test_idx = [], []
    for cls in (0, 1):
        pool = np.where((labels == cls) & (confirmed == 0))[0]
        rng.shuffle(pool)
        n_test = int(round(pool.size * test_size))
        test_idx.extend(pool[:n_test].tolist())
        train_idx.extend(pool[n_test:].tolist())
    train_idx.extend(np.where(confirmed == 1)[0].tolist())
    train_idx = np.sort(np.array(train_idx, dtype=int))
    test_idx = np.sort(np.array(test_idx, dtype=int))
    return train_idx, test_idx


def probability_histogram(prob: np.ndarray, labels: np.ndarray) -> dict:
    """概率分层直方图：按 0.1 宽分箱统计全部/异常/正常电池数与观测异常率。"""
    bin_idx = np.clip(np.digitize(prob, HIST_BINS[1:-1]), 0, len(HIST_BINS) - 2)
    rows = []
    for b in range(len(HIST_BINS) - 1):
        mask = bin_idx == b
        total = int(mask.sum())
        pos = int(labels[mask].sum()) if total else 0
        neg = total - pos
        observed = pos / total if total else float("nan")
        rows.append({"bin_lo": HIST_BINS[b], "bin_hi": HIST_BINS[b + 1],
                     "count": total, "abnormal": pos, "normal": neg,
                     "observed_rate": observed})
    return {"bins": HIST_BINS.tolist(), "rows": rows}


def train_and_score(matrix: np.ndarray, labels: np.ndarray,
                    confirmed: np.ndarray) -> ModelArtifacts:
    train_idx, test_idx = split_holdout(labels, confirmed)
    model = RandomForestClassifier(
        n_estimators=400,
        max_depth=6,
        min_samples_leaf=2,
        class_weight="balanced",
        random_state=config.SEED,
        n_jobs=1,
    )
    model.fit(matrix[train_idx], labels[train_idx])
    raw_prob = model.predict_proba(matrix)[:, 1]

    train_prob = model.predict_proba(matrix[train_idx])[:, 1]
    test_prob = raw_prob[test_idx]
    train_auc = float(roc_auc_score(labels[train_idx], train_prob))
    test_auc = float(roc_auc_score(labels[test_idx], test_prob))
    fpr, tpr, thr = roc_curve(labels[test_idx], test_prob)
    roc = {"fpr": fpr.tolist(), "tpr": tpr.tolist(), "thresholds": thr.tolist()}
    histogram = probability_histogram(test_prob, labels[test_idx])
    return ModelArtifacts(
        model=model, train_idx=train_idx, test_idx=test_idx, raw_prob=raw_prob,
        train_auc=train_auc, test_auc=test_auc, roc=roc, histogram=histogram,
    )
