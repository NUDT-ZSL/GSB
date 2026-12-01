"""三类决策阈值搜索（与最终分类使用同一个已训练模型）。

模型先输出每类后验概率，转成对数几率后对每类施加一个加性平移
阈值 delta_k：score_k = logit(p_k) + delta_k，argmax 决定类别。
delta 越大，该类越难被判到。对三类 delta 做网格枚举，按评估集
期望误判代价最小选择阈值组合，天然支持非对称代价矩阵。
"""

import numpy as np

from . import config


def log_proba(model, x):
    proba = np.clip(model.predict_proba(x), 1e-9, 1.0)
    return np.log(proba)


def apply_thresholds(log_prob, deltas):
    """对数几率加阈值后 argmax，返回预测类别。"""
    return np.argmax(log_prob + np.asarray(deltas).reshape(1, -1), axis=1)


def expected_cost(y_true, y_pred, cost_matrix):
    return float(cost_matrix[y_true.astype(int), y_pred.astype(int)].sum())


def confusion_matrix(y_true, y_pred):
    cm = np.zeros((config.N_CLASSES, config.N_CLASSES), dtype=int)
    for t, p in zip(y_true.astype(int), y_pred.astype(int)):
        cm[t, p] += 1
    return cm


def search_thresholds(model, x_eval, y_eval, cost_matrix,
                      grid=config.THRESHOLD_GRID):
    """全网格枚举三类阈值，返回搜索结果 dict 与代价曲线。"""
    log_prob = log_proba(model, x_eval)
    n = len(y_eval)

    baseline_pred = np.argmax(log_prob, axis=1)
    baseline_cost = expected_cost(y_eval, baseline_pred, cost_matrix)
    baseline_cm = confusion_matrix(y_eval, baseline_pred)

    best = None
    curve = []
    for d0 in grid:
        for d1 in grid:
            for d2 in grid:
                deltas = np.array([d0, d1, d2])
                pred = apply_thresholds(log_prob, deltas)
                cost = expected_cost(y_eval, pred, cost_matrix)
                curve.append({
                    "delta_concentrate": float(d0),
                    "delta_middling": float(d1),
                    "delta_gangue": float(d2),
                    "total_cost": cost,
                    "mean_cost": cost / n,
                })
                if best is None or cost < best["total_cost"]:
                    best = {
                        "deltas": deltas,
                        "total_cost": cost,
                        "pred": pred,
                    }

    best_pred = best["pred"]
    best_cm = confusion_matrix(y_eval, best_pred)
    result = {
        "threshold_deltas": best["deltas"].tolist(),
        "threshold_names": ["delta_concentrate", "delta_middling", "delta_gangue"],
        "grid": grid.tolist(),
        "n_eval": n,
        "baseline_total_cost": baseline_cost,
        "optimized_total_cost": best["total_cost"],
        "baseline_confusion": baseline_cm.tolist(),
        "optimized_confusion": best_cm.tolist(),
        "cost_weighted_error_rate": _weighted_error_rate(best_cm, cost_matrix),
        "baseline_weighted_error_rate": _weighted_error_rate(baseline_cm, cost_matrix),
    }
    curve_sorted = sorted(curve, key=lambda r: r["total_cost"])
    result["knee_points"] = _knee_points(curve_sorted)
    return result, curve_sorted, log_prob


def _weighted_error_rate(cm, cost_matrix):
    """代价加权误判率 = 误判代价 / 理论最大误判代价（全部按最重方向错判）。"""
    cm = np.asarray(cm, dtype=float)
    actual_cost = float(np.sum(cm * cost_matrix))
    worst = 0.0
    for k in range(config.N_CLASSES):
        n_k = cm[k].sum()
        worst += n_k * np.max(np.delete(cost_matrix[k], k))
    return actual_cost / worst if worst > 0 else 0.0


def _knee_points(curve_sorted):
    """从代价升序曲线中抽取关键拐点：
    最优点、代价进入前 5% 的起点，以及相邻代价首次明显跳变点。
    """
    costs = np.array([r["total_cost"] for r in curve_sorted], dtype=float)
    knees = []
    knees.append({"label": "全局最小代价点", **curve_sorted[0]})

    span = costs[-1] - costs[0]
    if span > 0:
        cutoff = costs[0] + 0.05 * span
        idx5 = int(np.searchsorted(costs, cutoff, side="right"))
        idx5 = min(idx5, len(curve_sorted) - 1)
        knees.append({"label": "最低5%代价区间上界点", **curve_sorted[idx5]})

        diffs = np.diff(costs)
        if len(diffs):
            jump_idx = int(np.argmax(diffs))
            knees.append({
                "label": "相邻组合最大代价跳变点",
                **curve_sorted[jump_idx + 1],
                "jump_from": curve_sorted[jump_idx]["total_cost"],
            })
    return knees
