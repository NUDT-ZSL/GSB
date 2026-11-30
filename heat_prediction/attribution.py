"""Worst-error case attribution and cross-batch stability checks."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C


def attribute_predictions(
    predictions: pd.DataFrame,
    feature_table: pd.DataFrame,
    latent: pd.DataFrame | None = None,
    top_n: int = C.TOP_ERROR_CASES,
) -> pd.DataFrame:
    """Classify the largest absolute errors with deterministic, explainable rules.

    Tags (priority order, all applicable tags are recorded):
      * burst_spike        - max 1h rolling count in the cohort's top decile
      * feature_missing    - missing-follower or cold-account ratio in top decile
      * encoding_drift     - any unknown platform/content value observed
      * other              - none of the above triggers
    """
    df = predictions.merge(feature_table, on="topic_id", how="left", validate="one_to_one")
    if latent is not None:
        df = df.merge(
            latent[["topic_id", "latent_burst", "latent_influence", "latent_link"]],
            on="topic_id",
            how="left",
            validate="one_to_one",
        )

    spike_thr = df["max_1h_spike"].quantile(0.9)
    missing_thr = df["missing_followers_ratio"].quantile(0.9)
    # Cold start uses a lower quantile so it remains an independent dimension
    # from hard missingness (which is rarer).
    cold_thr = df["cold_account_ratio"].quantile(0.75)
    drift_cols = [
        c for c in ("platform_unk_share", "content_unk_share") if c in df.columns
    ]
    drift_thr = (
        df[drift_cols].sum(axis=1).quantile(0.9)
        if drift_cols
        else 1.01
    )
    # Encoding drift = any unmapped platform/content value in the topic stream.
    has_unknown = (
        (df[drift_cols].sum(axis=1) > 0)
        if drift_cols
        else pd.Series(False, index=df.index)
    )

    def tags(row) -> str:
        found = []
        if row["max_1h_spike"] >= spike_thr:
            found.append("burst_spike")
        if max(row["missing_followers_ratio"], row["cold_account_ratio"]) >= missing_thr:
            found.append("feature_missing")
        if row["cold_account_ratio"] >= cold_thr:
            found.append("cold_start_accounts")
        if has_unknown.loc[row.name] and df.loc[row.name, drift_cols].sum() >= drift_thr:
            found.append("encoding_drift")
        return "|".join(found) if found else "other"

    df["attribution_tags"] = df.apply(tags, axis=1)
    df["abs_error"] = (df["true_heat"] - df["gbt_prediction"]).abs()
    df["error_direction"] = np.where(
        df["gbt_prediction"] > df["true_heat"], "over_predict", "under_predict"
    )

    keep_cols = [
        "topic_id",
        "true_heat",
        "gbt_prediction",
        "abs_error",
        "error_direction",
        "attribution_tags",
        "max_1h_spike",
        "first_hour_share",
        "missing_followers_ratio",
        "cold_account_ratio",
        "account_unseen_ratio",
        "platform_unk_share",
        "content_unk_share",
        "decay_weighted_heat",
        "link_rate",
        "hashtag_rate",
    ]
    if "latent_burst" in df.columns:
        keep_cols += ["latent_burst", "latent_influence", "latent_link"]
    worst = df.sort_values("abs_error", ascending=False, kind="mergesort").head(top_n)
    return worst[keep_cols].reset_index(drop=True)


def tag_summary(worst: pd.DataFrame) -> pd.DataFrame:
    exploded = (
        worst["attribution_tags"]
        .str.split("|")
        .explode()
        .value_counts()
        .rename_axis("attribution_tag")
        .reset_index(name="case_count")
    )
    exploded["share_of_worst_cases"] = exploded["case_count"] / len(worst)
    return exploded


def stability_check(
    predictions: pd.DataFrame,
    feature_table: pd.DataFrame,
    train_predictions: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Per-platform holdout metrics and train/holdout generalization gap."""
    df = predictions.merge(feature_table, on="topic_id", how="left", validate="one_to_one")
    platform_cols = [c for c in feature_table.columns if c.startswith("platform_P")]
    rows = []
    for col in platform_cols + ["platform___UNK__"]:
        if col not in df.columns:
            continue
        part = df[df[col] == 1]
        if part.empty:
            continue
        rows.append(
            {
                "segment": col,
                "n_topics": len(part),
                "rmse": float(np.sqrt(((part["true_heat"] - part["gbt_prediction"]) ** 2).mean())),
                "mae": float((part["true_heat"] - part["gbt_prediction"]).abs().mean()),
                "mean_true_heat": float(part["true_heat"].mean()),
                "mean_pred_heat": float(part["gbt_prediction"].mean()),
            }
        )
    overall_rmse = float(np.sqrt(((df["true_heat"] - df["gbt_prediction"]) ** 2).mean()))
    overall_mae = float((df["true_heat"] - df["gbt_prediction"]).abs().mean())
    train_rmse = train_mae = None
    if train_predictions is not None:
        train_rmse = float(
            np.sqrt(
                ((train_predictions["true_heat"] - train_predictions["gbt_prediction"]) ** 2).mean()
            )
        )
        train_mae = float(
            (train_predictions["true_heat"] - train_predictions["gbt_prediction"]).abs().mean()
        )
    stability = pd.DataFrame(rows)
    stability["rmse_gap_vs_overall"] = stability["rmse"] - overall_rmse
    ordered = stability.sort_values("segment", kind="mergesort").reset_index(drop=True)
    summary = pd.DataFrame(
        [
            {
                "segment": "ALL_HOLDOUT",
                "n_topics": len(df),
                "rmse": overall_rmse,
                "mae": overall_mae,
                "mean_true_heat": float(df["true_heat"].mean()),
                "mean_pred_heat": float(df["gbt_prediction"].mean()),
                "rmse_gap_vs_overall": 0.0,
            }
        ]
    )
    if train_rmse is not None:
        summary = pd.concat(
            [
                summary,
                pd.DataFrame(
                    [
                        {
                            "segment": "ALL_TRAIN",
                            "n_topics": len(train_predictions),
                            "rmse": train_rmse,
                            "mae": train_mae,
                            "mean_true_heat": float(train_predictions["true_heat"].mean()),
                            "mean_pred_heat": float(train_predictions["gbt_prediction"].mean()),
                            "rmse_gap_vs_overall": train_rmse - overall_rmse,
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )
    return pd.concat([ordered, summary], ignore_index=True)
