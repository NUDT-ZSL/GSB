"""评估指标: ECE / 分层校准曲线 / AUC / NDCG@k / Brier。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from .calibrate import brier_score


def ece(y: np.ndarray, p: np.ndarray, n_bins: int) -> tuple[float, list[dict]]:
    """等宽分桶 ECE, 同时返回每桶明细用于分层校准曲线。"""

    y = np.asarray(y, dtype=float)
    p = np.asarray(p, dtype=float)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = len(y)
    score = 0.0
    detail = []
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (p >= lo) & (p < hi if b < n_bins - 1 else p <= hi)
        count = int(mask.sum())
        if count == 0:
            detail.append(
                {"bin": b, "range": [float(lo), float(hi)], "count": 0,
                 "confidence": None, "accuracy": None}
            )
            continue
        conf = float(p[mask].mean())
        acc = float(y[mask].mean())
        score += count / total * abs(acc - conf)
        detail.append(
            {
                "bin": b,
                "range": [float(lo), float(hi)],
                "count": count,
                "confidence": conf,
                "accuracy": acc,
                "gap": abs(acc - conf),
            }
        )
    return float(score), detail


def auc_rank(y: np.ndarray, score: np.ndarray) -> float:
    """Mann-Whitney AUC, 同分按 0.5 处理; 单类别时返回 NaN。"""

    y = np.asarray(y, dtype=int)
    score = np.asarray(score, dtype=float)
    n_pos = int((y == 1).sum())
    n_neg = int((y == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    order = np.argsort(score, kind="mergesort")
    sorted_score = score[order]
    sorted_y = y[order]
    # 平均秩 (1-based), 同分共享平均秩
    ranks = np.empty(len(score), dtype=float)
    i = 0
    while i < len(score):
        j = i + 1
        while j < len(score) and sorted_score[j] == sorted_score[i]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        ranks[i:j] = avg_rank
        i = j
    sum_pos_ranks = float(ranks[sorted_y == 1].sum())
    return (sum_pos_ranks - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def _dcg(rels: np.ndarray, k: int) -> float:
    rels = rels[:k]
    if len(rels) == 0:
        return 0.0
    discounts = 1.0 / np.log2(np.arange(2, len(rels) + 2))
    return float(np.sum(rels * discounts))


def ndcg_at_k(
    events: list[dict],
    scores: np.ndarray,
    k: int,
    list_key: str = "user_id",
    label_key: str = "clicked",
) -> dict:
    """按 list_key 聚合为排序列表 (本数据 request_id 单条, 故按用户曝光序列)。

    仅含有正样本的列表参与平均; 同时报告列表覆盖率。
    """

    buckets: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for ev, s in zip(events, scores):
        buckets[ev[list_key]].append((float(s), int(ev[label_key])))

    values = []
    n_lists = len(buckets)
    n_eligible = 0
    for _, items in buckets.items():
        rels_model = np.array(
            [label for _, label in sorted(items, key=lambda t: -t[0])], dtype=float
        )
        rels_ideal = np.sort(rels_model)[::-1]
        idcg = _dcg(rels_ideal, k)
        if idcg <= 0:
            continue
        n_eligible += 1
        values.append(_dcg(rels_model, k) / idcg)
    return {
        "k": k,
        "list_key": list_key,
        "n_lists": n_lists,
        "n_eligible_lists": n_eligible,
        "ndcg": float(np.mean(values)) if values else float("nan"),
    }


def grouped_report(
    *,
    train_events: list[dict],
    eval_events: list[dict],
    eval_probs: np.ndarray,
    dimensions: list[tuple[str, str]],
    n_bins: int,
    prior_drift_threshold: float,
) -> list[dict]:
    """按维度分层输出样本量、ECE、校准曲线与先验漂移标记。"""

    # 训练段先验 (全量训练事件, 不受负采样影响)
    train_prior: dict[tuple[str, str], float] = {}
    train_count: dict[tuple[str, str], int] = {}
    for dim_name, key in dimensions:
        groups: dict[str, list[int]] = defaultdict(list)
        for ev in train_events:
            groups[ev[key]].append(ev["clicked"])
        for g, labels in groups.items():
            train_prior[(dim_name, g)] = float(np.mean(labels))
            train_count[(dim_name, g)] = len(labels)

    eval_index: dict[tuple[str, str], list[int]] = defaultdict(list)
    for idx, ev in enumerate(eval_events):
        for dim_name, key in dimensions:
            eval_index[(dim_name, ev[key])].append(idx)

    reports = []
    for (dim_name, group_value), idxs in sorted(eval_index.items()):
        y = np.array([eval_events[i]["clicked"] for i in idxs], dtype=float)
        p = eval_probs[idxs]
        ece_val, curve = ece(y, p, n_bins)
        eval_prior = float(y.mean())
        tr_prior = train_prior.get((dim_name, group_value))
        prior_delta = (
            abs(eval_prior - tr_prior) if tr_prior is not None else float("nan")
        )
        drifted = (
            tr_prior is not None and prior_delta > prior_drift_threshold
        )
        reports.append(
            {
                "dimension": dim_name,
                "group": group_value,
                "n_eval": len(idxs),
                "n_train": train_count.get((dim_name, group_value), 0),
                "ece": ece_val,
                "eval_click_prior": eval_prior,
                "train_click_prior": tr_prior,
                "prior_abs_delta": prior_delta,
                "drift_flag": bool(drifted),
                "drift_threshold": prior_drift_threshold,
                "brier": brier_score(y, p),
                "calibration_curve": curve,
            }
        )
    return reports
