"""特征贡献排序。

整体排序使用 GBT 自带的增益型 feature_importances_；
脉石专项使用排列重要性：仅在真实脉石样本上打乱某列，
观察“脉石被误判代价”的增量，增量越大说明该特征对抑制高代价
脉石混入越有效，从而把脉石判别有效特征与一般特征区分开。
"""

import numpy as np

from . import config
from .thresholds import apply_thresholds, log_proba


def gangue_misclass_cost(y_true, y_pred, cost_matrix):
    mask = y_true == config.CLASSES.index("gangue")
    return float(cost_matrix[y_true[mask], y_pred[mask]].sum())


def permutation_importance_gangue(model, x_eval, y_eval, feature_names,
                                  deltas, cost_matrix, seed=config.SEED,
                                  repeats=5):
    rng = np.random.default_rng(seed)
    base_log_prob = log_proba(model, x_eval)
    base_pred = apply_thresholds(base_log_prob, deltas)
    base_cost = gangue_misclass_cost(y_eval, base_pred, cost_matrix)

    gangue_idx = np.where(y_eval == config.CLASSES.index("gangue"))[0]
    rows = []
    for j, name in enumerate(feature_names):
        increments = []
        for _ in range(repeats):
            x_perm = x_eval.copy()
            shuffled = x_perm[gangue_idx, j].copy()
            rng.shuffle(shuffled)
            x_perm[gangue_idx, j] = shuffled
            perm_pred = apply_thresholds(log_proba(model, x_perm), deltas)
            increments.append(
                gangue_misclass_cost(y_eval, perm_pred, cost_matrix) - base_cost
            )
        rows.append({
            "feature": name,
            "gangue_cost_increase_mean": float(np.mean(increments)),
            "gangue_cost_increase_std": float(np.std(increments)),
        })
    rows.sort(key=lambda r: r["gangue_cost_increase_mean"], reverse=True)
    return rows, base_cost


def build_importance_report(model, feature_names, x_eval, y_eval, deltas,
                            cost_matrix):
    overall = [
        {"feature": name, "gain_importance": float(imp)}
        for name, imp in zip(feature_names, model.feature_importances_)
    ]
    overall.sort(key=lambda r: r["gain_importance"], reverse=True)

    gangue_rows, base_gangue_cost = permutation_importance_gangue(
        model, x_eval, y_eval, feature_names, deltas, cost_matrix
    )
    positive = [r for r in gangue_rows if r["gangue_cost_increase_mean"] > 0]
    for row in gangue_rows:
        row["effective_for_gangue"] = row["gangue_cost_increase_mean"] > 0

    return {
        "overall_gain_ranking": overall,
        "gangue_permutation_ranking": gangue_rows,
        "gangue_baseline_misclass_cost": base_gangue_cost,
        "gangue_effective_features": [r["feature"] for r in positive],
    }
