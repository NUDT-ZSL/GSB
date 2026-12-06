"""基于置换的特征重要性与区分性土壤性质子集筛选。"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.feature_selection import f_classif

from .config import PROPERTIES, PROPERTY_CN
from .ledger_loader import ValidSample


def compute_feature_importance(samples: list[ValidSample], labels: np.ndarray,
                              cfg: dict[str, Any], seed: int) -> dict[str, Any]:
    """以聚类标签为目标，对 5 项土壤性质做置换重要性并筛选子集。"""
    fcfg = cfg["features"]
    x_matrix = np.array([[sample.measurements[prop] for prop in PROPERTIES]
                         for sample in samples], dtype=float)
    y = np.asarray(labels, dtype=int)

    pipeline = Pipeline([
        ("scaler", StandardScaler()),
        ("classifier", LogisticRegression(
            C=float(fcfg.get("classifier_c", 1.0)), max_iter=2000,
            random_state=seed, solver="lbfgs")),
    ])
    pipeline.fit(x_matrix, y)
    baseline_accuracy = float(pipeline.score(x_matrix, y))

    perm = permutation_importance(
        pipeline, x_matrix, y,
        n_repeats=int(fcfg["n_repeats"]),
        random_state=seed,
        scoring=str(fcfg.get("scoring", "accuracy")),
        n_jobs=1,
    )
    imp_mean = {prop: float(perm.importances_mean[i]) for i, prop in enumerate(PROPERTIES)}
    imp_std = {prop: float(perm.importances_std[i]) for i, prop in enumerate(PROPERTIES)}

    f_stats, p_values = f_classif(StandardScaler().fit_transform(x_matrix), y)
    anova_f = {prop: float(f_stats[i]) for i, prop in enumerate(PROPERTIES)}
    anova_p = {prop: float(p_values[i]) for i, prop in enumerate(PROPERTIES)}

    corr = np.corrcoef(x_matrix, rowvar=False)
    max_abs_corr: dict[str, tuple[str, float]] = {}
    for i, prop in enumerate(PROPERTIES):
        others = [(PROPERTIES[j], abs(corr[i, j])) for j in range(len(PROPERTIES)) if j != i]
        others.sort(key=lambda item: item[1], reverse=True)
        partner, value = others[0]
        max_abs_corr[prop] = (partner, float(value))

    ranked = sorted(PROPERTIES, key=lambda prop: (-imp_mean[prop], prop))
    rank_of = {prop: rank + 1 for rank, prop in enumerate(ranked)}

    min_importance = float(fcfg["min_importance"])
    min_selected = int(fcfg["min_selected"])
    max_selected = int(fcfg["max_selected"])
    corr_threshold = float(fcfg["corr_redundancy_threshold"])

    selected: list[str] = [prop for prop in ranked if imp_mean[prop] >= min_importance]
    for prop in ranked:
        if len(selected) >= min_selected:
            break
        if prop not in selected:
            selected.append(prop)
    if len(selected) > max_selected:
        selected = selected[:max_selected]
    selected_set = set(selected)

    rows: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for prop in ranked:
        partner, corr_value = max_abs_corr[prop]
        is_selected = prop in selected_set
        reasons: list[str] = []
        if not is_selected:
            if imp_mean[prop] < min_importance:
                reasons.append(
                    f"置换重要性均值 {imp_mean[prop]:.4f} 低于选中阈值 {min_importance}，"
                    "打乱该性质后分类准确率几乎不下降，对簇间区分贡献弱")
            if rank_of[prop] > max_selected and imp_mean[prop] >= min_importance:
                reasons.append(f"重要性排名第 {rank_of[prop]}，超过最大选中数 {max_selected}")
            if corr_value >= corr_threshold:
                redundant_with = partner if partner in selected_set else None
                if redundant_with is not None:
                    reasons.append(
                        f"与已选特征 {PROPERTY_CN[redundant_with]}（{redundant_with}）"
                        f"皮尔逊相关 |r|={corr_value:.2f}≥{corr_threshold}，"
                        "信息高度冗余，保留排序更靠前的特征即可")
            if not reasons:
                reasons.append("按筛选规则未进入最终特征子集")
            reason_text = "；".join(reasons)
            rejected.append({
                "property": prop,
                "property_cn": PROPERTY_CN[prop],
                "rank": rank_of[prop],
                "perm_importance_mean": round(imp_mean[prop], 6),
                "perm_importance_std": round(imp_std[prop], 6),
                "anova_f": round(anova_f[prop], 4),
                "max_abs_corr_with": partner,
                "max_abs_corr": round(corr_value, 4),
                "rejection_reason": reason_text,
            })
        rows.append({
            "rank": rank_of[prop],
            "property": prop,
            "property_cn": PROPERTY_CN[prop],
            "perm_importance_mean": round(imp_mean[prop], 6),
            "perm_importance_std": round(imp_std[prop], 6),
            "anova_f": round(anova_f[prop], 4),
            "anova_p": f"{anova_p[prop]:.3e}",
            "max_abs_corr_with": partner,
            "max_abs_corr": round(corr_value, 4),
            "selected": int(is_selected),
            "rejection_reason": "" if is_selected else next(
                item["rejection_reason"] for item in rejected if item["property"] == prop),
        })

    selection = {
        "seed": seed,
        "method": "permutation_importance_with_logistic_regression_on_cluster_labels",
        "n_repeats": int(fcfg["n_repeats"]),
        "scoring": str(fcfg.get("scoring", "accuracy")),
        "classifier_baseline_accuracy": round(baseline_accuracy, 6),
        "rules": {
            "min_importance": min_importance,
            "min_selected": min_selected,
            "max_selected": max_selected,
            "corr_redundancy_threshold": corr_threshold,
        },
        "ranking": rows,
        "selected_features": [
            {"property": prop, "property_cn": PROPERTY_CN[prop],
             "rank": rank_of[prop],
             "perm_importance_mean": round(imp_mean[prop], 6),
             "perm_importance_std": round(imp_std[prop], 6)}
            for prop in selected
        ],
        "rejected_features": rejected,
        "selection_rule_summary": (
            "先按置换重要性均值降序排序；保留重要性不低于阈值的性质，"
            f"不足 {min_selected} 个时按排名补足，超过 {max_selected} 个时仅保留前 "
            f"{max_selected} 个；高相关冗余特征在剔除理由中注明。"
        ),
    }
    return selection
