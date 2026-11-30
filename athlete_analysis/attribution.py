from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd


def detect_suspicious_quality_labels(
    frame: pd.DataFrame,
    group_column: str,
    action_column: str,
    quality_column: str,
    quality_ordinal: dict[str, int],
    config: dict[str, Any],
) -> pd.DataFrame:
    min_peers = int(config.get("min_same_group_peers", 3))
    min_grade_gap = int(config.get("min_grade_gap", 2))
    better_fraction_threshold = float(config.get("peer_better_fraction_threshold", 0.85))
    min_robust_z = float(config.get("min_robust_z", 1.5))
    mad_scale = float(config.get("mad_scale", 1.4826))
    mad_floor = float(config.get("mad_floor", 0.5))

    work = pd.DataFrame(
        {
            "record_id": frame["record_id"].astype(str)
            if "record_id" in frame
            else np.arange(len(frame)).astype(str),
            group_column: frame[group_column].astype(str).to_numpy(),
            "action_label": frame[action_column].astype(str).to_numpy(),
            "quality_label": frame[quality_column].astype(str).to_numpy(),
        }
    )
    work["quality_ordinal"] = work["quality_label"].map(quality_ordinal)
    if work["quality_ordinal"].isna().any():
        missing = sorted(work.loc[work["quality_ordinal"].isna(), "quality_label"].unique())
        raise ValueError(f"质量标签无法映射到质量顺序: {missing}")

    results: list[dict[str, Any]] = []
    for (group_value, action_value), group in work.groupby(
        [group_column, "action_label"], sort=True, dropna=False
    ):
        group_key = f"{group_value}|{action_value}"
        ordinals = group["quality_ordinal"].to_numpy(dtype=float)
        records = group["record_id"].tolist()
        quality_labels = group["quality_label"].tolist()
        count = len(group)
        for position, (record_id, quality_label, value) in enumerate(
            zip(records, quality_labels, ordinals)
        ):
            peers = np.delete(ordinals, position)
            peer_count = int(len(peers))
            if peer_count < min_peers:
                results.append(
                    {
                        "record_id": record_id,
                        "group_key": group_key,
                        "quality_label": quality_label,
                        "quality_ordinal": int(value),
                        "suspected_label_issue": 0,
                        "peer_count": peer_count,
                        "peer_median_quality_ordinal": float(np.median(peers))
                        if peer_count
                        else None,
                        "peer_mad": float(
                            np.median(np.abs(peers - np.median(peers)))
                        )
                        if peer_count
                        else None,
                        "grade_gap_vs_peer_median": None,
                        "peer_better_fraction": None,
                        "robust_z": None,
                        "suspicion_score": 0.0,
                        "suspicion_status": "insufficient_same_group_peers",
                    }
                )
                continue
            peer_median = float(np.median(peers))
            peer_mad = float(np.median(np.abs(peers - peer_median)))
            grade_gap = float(value - peer_median)
            peer_better_fraction = float(np.mean(peers < value))
            robust_z = (value - peer_median) / (mad_scale * peer_mad + mad_floor)
            suspected = bool(
                grade_gap >= min_grade_gap
                and peer_better_fraction >= better_fraction_threshold
                and robust_z >= min_robust_z
            )
            suspicion_score = max(0.0, grade_gap) * (0.5 + peer_better_fraction)
            results.append(
                {
                    "record_id": record_id,
                    "group_key": group_key,
                    "quality_label": quality_label,
                    "quality_ordinal": int(value),
                    "suspected_label_issue": int(suspected),
                    "peer_count": peer_count,
                    "peer_median_quality_ordinal": peer_median,
                    "peer_mad": peer_mad,
                    "grade_gap_vs_peer_median": grade_gap,
                    "peer_better_fraction": peer_better_fraction,
                    "robust_z": robust_z,
                    "suspicion_score": suspicion_score,
                    "suspicion_status": "candidate" if suspected else "not_candidate",
                }
            )

    result = pd.DataFrame(results)
    result["group_column"] = group_column
    result["peer_rule"] = (
        f"grade_gap>={min_grade_gap} and peer_better_fraction>="
        f"{better_fraction_threshold:g} and robust_z>={min_robust_z:g} "
        f"and peer_count>={min_peers}"
    )
    result["peer_quality_rule"] = (
        "在同一 athlete_id+action_label 分组内做留一比较；质量序数值越小越好；"
        "peer_better_fraction 表示其余记录中质量优于当前记录的比例"
    )
    result["thresholds"] = json.dumps(
        {
            "min_same_group_peers": min_peers,
            "min_grade_gap": min_grade_gap,
            "peer_better_fraction_threshold": better_fraction_threshold,
            "min_robust_z": min_robust_z,
            "mad_scale": mad_scale,
            "mad_floor": mad_floor,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return result


def _feature_importance_lookup(
    importance_table: pd.DataFrame,
    task: str,
    model: str,
) -> pd.DataFrame:
    subset = importance_table.loc[
        (importance_table["task"] == task) & (importance_table["model"] == model)
    ].copy()
    if subset.empty:
        return pd.DataFrame(
            columns=["feature", "permutation_rank", "permutation_mean"]
        )
    return subset[
        ["feature", "permutation_rank", "permutation_mean", "impurity_rank"]
    ].copy()


def _json_string(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def attribute_errors(
    full_frame: pd.DataFrame,
    predictions: pd.DataFrame,
    test_frame: pd.DataFrame,
    x_train: pd.DataFrame,
    x_test: pd.DataFrame,
    feature_metadata: pd.DataFrame,
    importance_table: pd.DataFrame,
    suspicious_labels: pd.DataFrame,
    action_classes: list[str],
    quality_classes: list[str],
    group_column: str,
    primary_action_model: str,
    config: dict[str, Any],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    top_key_features = int(config.get("attribution_key_features", 10))
    n_deviations = int(config.get("attribution_deviations", 4))
    z_threshold = float(config.get("attribution_z_threshold", 1.0))

    x_train = x_train.reset_index(drop=True)
    x_test = x_test.reset_index(drop=True)
    metadata_lookup = (
        feature_metadata.drop_duplicates("feature").set_index("feature")
        if not feature_metadata.empty
        else pd.DataFrame()
    )
    action_importance = _feature_importance_lookup(
        importance_table, "action", primary_action_model
    )
    quality_importance = _feature_importance_lookup(
        importance_table, "quality", "random_forest_action_conditioned"
    )
    quality_sensor = quality_importance.loc[
        ~quality_importance["feature"].str.startswith("action_context__")
    ]

    numeric_metadata_types = {
        "numeric",
        "derived_symmetry",
        "derived_imbalance",
    }
    numeric_features = [
        feature
        for feature in x_train.columns
        if feature in metadata_lookup.index
        and metadata_lookup.at[feature, "source_type"] in numeric_metadata_types
    ]
    if not numeric_features:
        numeric_features = list(x_train.columns)
    train_means = x_train[numeric_features].mean()
    train_stds = x_train[numeric_features].std(ddof=0).replace(0, np.nan)

    action_top = action_importance.loc[
        action_importance["feature"].isin(numeric_features)
    ].head(top_key_features)
    quality_top = quality_sensor.loc[
        quality_sensor["feature"].isin(numeric_features)
    ].head(top_key_features)
    action_feature_set = action_top["feature"].tolist()
    quality_feature_set = quality_top["feature"].tolist()
    candidate_features = list(dict.fromkeys(action_feature_set + quality_feature_set))

    def z_values(row_index: int, features: list[str]) -> list[dict[str, Any]]:
        if not features:
            return []
        values = x_test.loc[row_index, features].astype(float)
        z_scores = (values - train_means[features]) / train_stds[features]
        deviations: list[dict[str, Any]] = []
        action_rank_lookup = dict(
            zip(action_importance["feature"], action_importance["permutation_rank"])
        )
        quality_rank_lookup = dict(
            zip(quality_importance["feature"], quality_importance["permutation_rank"])
        )
        for feature in features:
            z_score = float(z_scores[feature]) if np.isfinite(z_scores[feature]) else 0.0
            if abs(z_score) < z_threshold:
                continue
            source_type = (
                str(metadata_lookup.at[feature, "source_type"])
                if feature in metadata_lookup.index
                else ""
            )
            deviations.append(
                {
                    "feature": feature,
                    "source_type": source_type,
                    "value": float(values[feature]),
                    "train_mean": float(train_means[feature]),
                    "train_std": float(train_stds[feature])
                    if np.isfinite(train_stds[feature])
                    else 0.0,
                    "z_score": z_score,
                    "direction": "above_train_mean" if z_score > 0 else "below_train_mean",
                    "action_importance_rank": int(action_rank_lookup[feature])
                    if feature in action_rank_lookup
                    and np.isfinite(action_rank_lookup[feature])
                    else None,
                    "quality_importance_rank": int(quality_rank_lookup[feature])
                    if feature in quality_rank_lookup
                    and np.isfinite(quality_rank_lookup[feature])
                    else None,
                }
            )
        deviations.sort(
            key=lambda item: (
                -abs(item["z_score"]),
                item["action_importance_rank"] or 10**9,
                item["feature"],
            )
        )
        return deviations[:n_deviations]

    suspicious_lookup = suspicious_labels.set_index("record_id")
    validation_pred = predictions.copy().reset_index(drop=True)
    test_reset = test_frame.reset_index(drop=True)
    for column in ("action_subtype", "venue"):
        if column in test_reset:
            validation_pred[column] = test_reset[column].to_numpy()

    details: list[dict[str, Any]] = []
    for row_index, row in validation_pred.iterrows():
        action_correct = bool(row["action_correct_primary"])
        quality_correct = bool(row["quality_correct_primary"])
        if action_correct and quality_correct:
            continue
        if not action_correct and quality_correct:
            stage = "action_category"
            stage_label = "动作类别环节"
        elif action_correct and not quality_correct:
            stage = "quality_grade"
            stage_label = "质量等级环节"
        else:
            stage = "both_action_and_quality"
            stage_label = "动作类别与质量等级均错（质量错可能由动作路由错误放大）"

        record_id = str(row["record_id"])
        suspicion = (
            suspicious_lookup.loc[record_id].to_dict()
            if record_id in suspicious_lookup.index
            else {}
        )
        feature_deviations = z_values(row_index, candidate_features)
        action_deviations = z_values(row_index, action_feature_set)
        quality_deviations = z_values(row_index, quality_feature_set)
        categorical_context = {
            column: str(row[column])
            for column in ("action_subtype", "venue")
            if column in row and not pd.isna(row[column])
        }
        details.append(
            {
                "error_id": f"E{len(details) + 1:05d}",
                "record_id": record_id,
                "athlete_id": str(row[group_column]),
                "error_stage": stage,
                "error_stage_label": stage_label,
                "action_correct": int(action_correct),
                "quality_correct": int(quality_correct),
                "true_action": str(row["y_true_action"]),
                "predicted_action": str(row["y_pred_action_primary"]),
                "true_quality": str(row["y_true_quality"]),
                "predicted_quality": str(row["y_pred_quality_primary"]),
                "categorical_context": categorical_context,
                "action_key_feature_deviations": action_deviations,
                "quality_key_feature_deviations": quality_deviations,
                "combined_key_feature_deviations": feature_deviations,
                "suspected_label_issue": int(suspicion.get("suspected_label_issue", 0)),
                "suspicion_status": suspicion.get("suspicion_status", "not_evaluated"),
                "suspicion_score": suspicion.get("suspicion_score"),
                "peer_count": suspicion.get("peer_count"),
                "peer_median_quality_ordinal": suspicion.get(
                    "peer_median_quality_ordinal"
                ),
                "grade_gap_vs_peer_median": suspicion.get("grade_gap_vs_peer_median"),
                "peer_better_fraction": suspicion.get("peer_better_fraction"),
                "robust_z": suspicion.get("robust_z"),
                "suspicion_rule": suspicion.get("peer_rule"),
                "peer_quality_rule": suspicion.get("peer_quality_rule"),
                "generator_anomaly_audit": (
                    ""
                    if "injected_anomaly" not in test_reset
                    or pd.isna(test_reset.at[row_index, "injected_anomaly"])
                    else str(test_reset.at[row_index, "injected_anomaly"])
                ),
            }
        )

    detail_frame = pd.DataFrame(details)
    if detail_frame.empty:
        detail_frame = pd.DataFrame(
            columns=[
                "error_id",
                "record_id",
                "athlete_id",
                "error_stage",
                "true_action",
                "predicted_action",
                "true_quality",
                "predicted_quality",
                "suspected_label_issue",
            ]
        )

    stage_counts = (
        detail_frame["error_stage"].value_counts().sort_index().to_dict()
        if not detail_frame.empty
        else {}
    )
    action_confusions = (
        detail_frame.groupby(["true_action", "predicted_action"], sort=True)
        .size()
        .reset_index(name="count")
        .to_dict("records")
        if not detail_frame.empty
        else []
    )
    quality_confusions = (
        detail_frame.groupby(["true_quality", "predicted_quality"], sort=True)
        .size()
        .reset_index(name="count")
        .to_dict("records")
        if not detail_frame.empty
        else []
    )
    summary = {
        "n_validation_errors": int(len(detail_frame)),
        "error_rate": float(len(detail_frame) / max(len(validation_pred), 1)),
        "stage_counts": stage_counts,
        "action_confusions": action_confusions,
        "quality_confusions": quality_confusions,
        "n_suspected_label_issues_among_errors": int(
            detail_frame["suspected_label_issue"].sum()
        )
        if "suspected_label_issue" in detail_frame
        else 0,
        "review_fields": [
            "error_stage",
            "action_correct",
            "quality_correct",
            "action_key_feature_deviations",
            "quality_key_feature_deviations",
            "suspected_label_issue",
            "peer_count",
            "peer_median_quality_ordinal",
            "grade_gap_vs_peer_median",
            "peer_better_fraction",
            "robust_z",
            "suspicion_rule",
        ],
        "method_note": (
            "动作与质量均正确时不算错分；仅动作错归为 action_category，仅质量错归为 "
            "quality_grade，两者均错归为 both_action_and_quality。关键特征偏离使用训练集"
            "均值与总体标准差计算 z 分数，并仅在动作/质量置换重要性靠前的数值或派生特征中"
            "挑选；类别特征以原始文本值单独列示。"
        ),
        "records": details,
    }
    return detail_frame, summary


def error_frame_for_csv(detail_frame: pd.DataFrame) -> pd.DataFrame:
    if detail_frame.empty:
        return detail_frame
    output = detail_frame.copy()
    for column in (
        "categorical_context",
        "action_key_feature_deviations",
        "quality_key_feature_deviations",
        "combined_key_feature_deviations",
    ):
        if column in output:
            output[column] = output[column].apply(
                lambda value: _json_string(value)
                if isinstance(value, (dict, list))
                else value
            )
    return output
