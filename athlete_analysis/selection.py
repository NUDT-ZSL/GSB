from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
from sklearn.feature_selection import VarianceThreshold, mutual_info_classif


def _safe_normalize(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=float)
    values = np.where(np.isfinite(values), values, 0.0)
    maximum = float(values.max()) if len(values) else 0.0
    if maximum <= 0.0:
        return np.zeros_like(values)
    return values / maximum


def _discrete_mask(frame: pd.DataFrame) -> np.ndarray:
    mask: list[bool] = []
    for column in frame.columns:
        unique_count = int(frame[column].nunique(dropna=False))
        mask.append(unique_count <= 2)
    return np.asarray(mask, dtype=bool)


def _combined_mutual_information(
    frame: pd.DataFrame,
    action: np.ndarray,
    quality: np.ndarray,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    discrete = _discrete_mask(frame)
    mi_action = mutual_info_classif(
        frame.to_numpy(dtype=float),
        action,
        discrete_features=discrete,
        n_neighbors=3,
        random_state=seed,
    )
    mi_quality = mutual_info_classif(
        frame.to_numpy(dtype=float),
        quality,
        discrete_features=discrete,
        n_neighbors=3,
        random_state=seed + 1,
    )
    combined = 0.5 * (_safe_normalize(mi_action) + _safe_normalize(mi_quality))
    return mi_action, mi_quality, combined


def _stratified_subsample(
    labels: np.ndarray,
    fraction: float,
    rng: np.random.Generator,
) -> np.ndarray:
    indices: list[np.ndarray] = []
    for label in sorted(set(labels.tolist())):
        group = np.flatnonzero(labels == label)
        count = max(1, int(math.ceil(len(group) * fraction)))
        count = min(count, len(group))
        indices.append(rng.choice(group, size=count, replace=False))
    merged = np.concatenate(indices)
    return np.sort(merged)


def _correlation_clusters(
    frame: pd.DataFrame,
    threshold: float,
) -> tuple[list[list[str]], dict[tuple[str, str], float]]:
    if frame.shape[1] <= 1:
        return [[column] for column in frame.columns], {}
    correlation = frame.corr(method="spearman").abs()
    columns = list(frame.columns)
    parent = {column: column for column in columns}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        root_left = find(left)
        root_right = find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    pair_correlations: dict[tuple[str, str], float] = {}
    for left_index, left in enumerate(columns):
        for right in columns[left_index + 1 :]:
            value = correlation.at[left, right]
            if np.isfinite(value) and value >= threshold:
                union(left, right)
                pair_correlations[(left, right)] = float(value)
    groups: dict[str, list[str]] = {}
    for column in columns:
        groups.setdefault(find(column), []).append(column)
    clusters = [sorted(group) for group in groups.values()]
    clusters.sort(key=lambda item: (-len(item), item[0]))
    return clusters, pair_correlations


def select_features(
    frame: pd.DataFrame,
    action: np.ndarray,
    quality: np.ndarray,
    seed: int,
    config: dict[str, Any],
) -> tuple[list[str], pd.DataFrame, dict[str, Any]]:
    if frame.shape[1] == 0:
        raise ValueError("编码后的特征矩阵为空")
    if len(frame) != len(action) or len(frame) != len(quality):
        raise ValueError("特征矩阵与标签长度不一致")

    variance_threshold = float(config.get("variance_threshold", 1e-10))
    mi_top_k = int(config.get("mi_top_k", 24))
    stability_repeats = int(config.get("stability_repeats", 20))
    stability_subsample = float(config.get("stability_subsample", 0.8))
    stability_threshold = float(config.get("stability_threshold", 0.6))
    correlation_threshold = float(config.get("correlation_threshold", 0.9))
    top_fraction = float(config.get("stability_top_fraction", 0.65))
    minimum_selected = int(config.get("min_selected_features", 5))

    all_features = list(frame.columns)
    variances = frame.var(axis=0, ddof=0).to_numpy(dtype=float)
    variance_selector = VarianceThreshold(threshold=variance_threshold)
    variance_selector.fit(frame.to_numpy(dtype=float))
    variance_mask = variance_selector.get_support()
    variance_passed = [feature for feature, keep in zip(all_features, variance_mask) if keep]
    if not variance_passed:
        raise ValueError("方差阈值后没有剩余特征，请检查输入数据")

    variance_frame = frame.loc[:, variance_passed]
    mi_action, mi_quality, mi_combined = _combined_mutual_information(
        variance_frame, action, quality, seed
    )
    mi_rows = pd.DataFrame(
        {
            "feature": variance_passed,
            "variance": variances[variance_mask],
            "mi_action": mi_action,
            "mi_quality": mi_quality,
            "mi_score": mi_combined,
        }
    )
    mi_rows = mi_rows.sort_values(
        ["mi_score", "mi_action", "mi_quality", "feature"],
        ascending=[False, False, False, True],
        kind="mergesort",
    ).reset_index(drop=True)

    if mi_top_k <= 0:
        mi_top_k = max(12, min(30, int(math.sqrt(max(len(variance_passed), 1)) * 3)))
    mi_top_k = max(1, min(mi_top_k, len(mi_rows)))
    mi_top = mi_rows.head(mi_top_k).copy()
    mi_top["mi_rank"] = np.arange(1, len(mi_top) + 1)

    stability_frame = variance_frame.loc[:, mi_top["feature"].tolist()]
    combo_labels = np.char.add(np.char.add(action.astype(str), "|"), quality.astype(str))
    selection_counts = np.zeros(stability_frame.shape[1], dtype=float)
    completed_repeats = 0
    selected_per_repeat = max(
        max(3, minimum_selected),
        int(math.ceil(stability_frame.shape[1] * top_fraction)),
    )
    selected_per_repeat = min(selected_per_repeat, stability_frame.shape[1])
    rng = np.random.default_rng(seed + 2027)
    for repeat in range(max(1, stability_repeats)):
        row_indices = _stratified_subsample(combo_labels, stability_subsample, rng)
        sampled_action = action[row_indices]
        sampled_quality = quality[row_indices]
        if len(set(sampled_action.tolist())) < 2 or len(set(sampled_quality.tolist())) < 2:
            continue
        sampled = stability_frame.iloc[row_indices]
        _, _, sampled_mi = _combined_mutual_information(
            sampled,
            sampled_action,
            sampled_quality,
            seed + 3001 + repeat * 17,
        )
        order = np.lexsort(
            (
                np.asarray(stability_frame.columns, dtype=object),
                -sampled_mi,
            )
        )
        chosen = order[:selected_per_repeat]
        selection_counts[chosen] += 1.0
        completed_repeats += 1

    denominator = max(completed_repeats, 1)
    frequencies = selection_counts / denominator
    if completed_repeats == 0:
        frequencies = np.ones(stability_frame.shape[1], dtype=float)
    stability_table = pd.DataFrame(
        {
            "feature": stability_frame.columns,
            "selection_frequency": frequencies,
        }
    ).merge(mi_top[["feature", "mi_rank", "mi_score"]], on="feature", how="left")
    stability_table["stable"] = stability_table["selection_frequency"] >= stability_threshold

    if not stability_table["stable"].any():
        fallback_count = min(max(3, minimum_selected), len(stability_table))
        stability_table = stability_table.sort_values(
            ["selection_frequency", "mi_score", "feature"],
            ascending=[False, False, True],
            kind="mergesort",
        )
        stability_table.loc[
            stability_table.index[:fallback_count], "stable"
        ] = True

    stable_features = stability_table.loc[
        stability_table["stable"], "feature"
    ].tolist()
    stable_features = sorted(
        stable_features,
        key=lambda feature: (
            -float(
                stability_table.loc[
                    stability_table["feature"] == feature, "selection_frequency"
                ].iloc[0]
            ),
            -float(
                stability_table.loc[
                    stability_table["feature"] == feature, "mi_score"
                ].iloc[0]
            ),
            feature,
        ),
    )

    stable_frame = stability_frame.loc[:, stable_features]
    clusters, pair_correlations = _correlation_clusters(stable_frame, correlation_threshold)
    selected: list[str] = []
    correlated_rejections: dict[str, dict[str, Any]] = {}
    for cluster in clusters:
        if len(cluster) == 1:
            selected.append(cluster[0])
            continue
        ranked = sorted(
            cluster,
            key=lambda feature: (
                -float(
                    stability_table.loc[
                        stability_table["feature"] == feature, "selection_frequency"
                    ].iloc[0]
                ),
                -float(
                    stability_table.loc[
                        stability_table["feature"] == feature, "mi_score"
                    ].iloc[0]
                ),
                feature,
            ),
        )
        representative = ranked[0]
        selected.append(representative)
        for rejected in ranked[1:]:
            pair_key = (
                (rejected, representative)
                if (rejected, representative) in pair_correlations
                else (representative, rejected)
            )
            correlated_rejections[rejected] = {
                "representative": representative,
                "correlation": pair_correlations.get(pair_key),
                "cluster": cluster,
            }

    if len(selected) < minimum_selected:
        selected_set = set(selected)
        for feature in mi_top["feature"].tolist():
            if feature in selected_set:
                continue
            if any(
                pair_correlations.get((feature, kept), 0.0) >= correlation_threshold
                or pair_correlations.get((kept, feature), 0.0) >= correlation_threshold
                for kept in selected
            ):
                continue
            selected.append(feature)
            selected_set.add(feature)
            if len(selected) >= minimum_selected:
                break

    selected = sorted(
        set(selected),
        key=lambda feature: (
            -float(
                stability_table.loc[
                    stability_table["feature"] == feature, "selection_frequency"
                ].iloc[0]
            )
            if feature in set(stability_table["feature"])
            else 1.0,
            -float(
                mi_rows.loc[mi_rows["feature"] == feature, "mi_score"].iloc[0]
                if feature in set(mi_rows["feature"])
                else 0.0
            ),
            feature,
        ),
    )

    table_rows: list[dict[str, Any]] = []
    mi_lookup = mi_rows.set_index("feature")
    stability_lookup = stability_table.set_index("feature")
    selected_set = set(selected)
    for feature in all_features:
        row: dict[str, Any] = {
            "feature": feature,
            "variance": float(variances[all_features.index(feature)]),
            "mi_action": float(mi_lookup.at[feature, "mi_action"])
            if feature in mi_lookup.index
            else np.nan,
            "mi_quality": float(mi_lookup.at[feature, "mi_quality"])
            if feature in mi_lookup.index
            else np.nan,
            "mi_score": float(mi_lookup.at[feature, "mi_score"])
            if feature in mi_lookup.index
            else np.nan,
            "mi_rank": float(mi_lookup.at[feature, "mi_rank"])
            if feature in mi_lookup.index and "mi_rank" in mi_lookup.columns
            else np.nan,
            "selection_frequency": float(
                stability_lookup.at[feature, "selection_frequency"]
            )
            if feature in stability_lookup.index
            else np.nan,
            "status": "rejected",
            "stage": "",
            "reason_code": "",
            "reason": "",
            "correlated_with": "",
            "correlation": np.nan,
        }
        if feature in selected_set:
            row["status"] = "selected"
            row["stage"] = "final"
            row["reason_code"] = "selected"
            row["reason"] = "通过方差、互信息、重采样稳定性与相关性去重复核"
        elif not variance_mask[all_features.index(feature)]:
            row["stage"] = "variance"
            row["reason_code"] = "near_zero_variance"
            row["reason"] = f"训练集方差 {row['variance']:.3g} <= 阈值 {variance_threshold:g}"
        elif feature not in set(mi_top["feature"]):
            row["stage"] = "mutual_information"
            row["reason_code"] = "mi_rank_below_cutoff"
            row["reason"] = (
                f"互信息综合得分排名未进入前 {mi_top_k}；"
                "该排名由动作互信息与质量互信息归一化后等权平均得到"
            )
        elif feature in stability_lookup.index and not bool(
            stability_lookup.at[feature, "stable"]
        ):
            row["stage"] = "stability"
            row["reason_code"] = "unstable_across_subsamples"
            row["reason"] = (
                f"分层重采样入选频率 {row['selection_frequency']:.3f} "
                f"< 阈值 {stability_threshold:.3f}"
            )
        elif feature in correlated_rejections:
            detail = correlated_rejections[feature]
            row["stage"] = "correlation"
            row["reason_code"] = "redundant_correlated_feature"
            if detail["correlation"] is None:
                row["reason"] = (
                    f"与保留特征 {detail['representative']} 位于同一相关性簇"
                    f"（阈值 {correlation_threshold:.3f}，经簇内传递连接），"
                    "仅保留稳定性与互信息综合更优的代表"
                )
            else:
                row["reason"] = (
                    f"与保留特征 {detail['representative']} 的 |Spearman r|="
                    f"{detail['correlation']:.3f} >= {correlation_threshold:.3f}，"
                    "仅保留稳定性与互信息综合更优的代表"
                )
            row["correlated_with"] = detail["representative"]
            row["correlation"] = (
                detail["correlation"] if detail["correlation"] is not None else np.nan
            )
        else:
            row["stage"] = "stability"
            row["reason_code"] = "not_selected_after_stability_review"
            row["reason"] = "未进入最终稳定性保留集合"
        table_rows.append(row)

    table = pd.DataFrame(table_rows)
    table = table.sort_values(
        ["status", "stage", "mi_score", "feature"],
        ascending=[True, True, False, True],
        kind="mergesort",
    ).reset_index(drop=True)

    correlations = []
    for (left, right), value in sorted(
        pair_correlations.items(), key=lambda item: (-item[1], item[0])
    )[:50]:
        correlations.append(
            {
                "left": left,
                "right": right,
                "abs_spearman": value,
                "threshold": correlation_threshold,
                "decision": "same_correlation_cluster",
            }
        )

    summary = {
        "selected_features": selected,
        "selected_count": len(selected),
        "candidate_count": len(all_features),
        "variance_passed_count": len(variance_passed),
        "mi_top_k": mi_top_k,
        "mi_top_features": mi_top["feature"].tolist(),
        "stable_feature_count": len(stable_features),
        "stability_candidate_count": len(stable_features),
        "rejection_counts": table.loc[
            table["status"] == "rejected", "reason_code"
        ].value_counts().sort_index().to_dict(),
        "selected_table": table.loc[table["status"] == "selected"].to_dict("records"),
        "rejected_table": table.loc[table["status"] == "rejected"].to_dict("records"),
        "correlation_clusters": [
            {
                "cluster": cluster,
                "selected_representative": next(
                    (feature for feature in cluster if feature in selected_set), None
                ),
            }
            for cluster in clusters
        ],
        "correlation_pairs": correlations,
        "parameters": {
            "variance_threshold": variance_threshold,
            "mi_top_k": mi_top_k,
            "stability_repeats": stability_repeats,
            "stability_subsample": stability_subsample,
            "stability_threshold": stability_threshold,
            "stability_top_fraction": top_fraction,
            "correlation_threshold": correlation_threshold,
            "minimum_selected_features": minimum_selected,
            "mi_aggregation": "0.5*normalized(MI_action)+0.5*normalized(MI_quality)",
            "correlation": "absolute Spearman correlation on training subset",
            "seed": seed,
        },
    }
    return selected, table, summary
