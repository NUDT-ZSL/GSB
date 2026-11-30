"""End-to-end deterministic heat-prediction pipeline."""

from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

from . import config as C
from .attribution import attribute_predictions, stability_check, tag_summary
from .dedup import dedup_events, filter_early_window
from .encoding import (
    AccountTargetEncoder,
    CategoryAligner,
    add_content_shares,
    one_hot_categories,
)
from .features import FeatureBuilder
from .interactions import add_cross_columns, select_cross_features
from .intervals import coverage_report, quantile_interval, residual_normal_interval
from .importance import combined_importance
from .models import (
    evaluate,
    train_gbt_with_early_stop,
    train_linear_baseline,
    train_quantile_models,
)


def _read_batch(data_dir: str, batch: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    events = pd.read_csv(f"{data_dir}/{batch}_events.csv")
    edges = pd.read_csv(f"{data_dir}/{batch}_edges.csv")
    topics = pd.read_csv(f"{data_dir}/{batch}_topics.csv")
    return events, edges, topics


def _prepare_batch(
    events: pd.DataFrame,
    edges: pd.DataFrame,
    builder: FeatureBuilder,
    aligner: CategoryAligner,
    encoder: AccountTargetEncoder,
    topics: pd.DataFrame,
    oof: bool,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    deduped, dedup_report = dedup_events(events)
    early, _ = filter_early_window(deduped)
    features, fill_log = builder.transform(early, edges, dedup_report)

    aligned, alignment_report = aligner.transform(early)
    features = add_content_shares(features, aligned, aligner)
    features, dummy_cols = one_hot_categories(features)

    if oof:
        te_table = encoder.fit_transform_oof(aligned, topics)
    else:
        te_table = encoder.transform(aligned)
    features = features.merge(te_table, on="topic_id", how="left", validate="one_to_one")
    return features, fill_log, alignment_report


def run_pipeline(data_dir: str, out_dir: str, seed: int) -> dict:
    os.makedirs(out_dir, exist_ok=True)

    train_events, train_edges, train_topics = _read_batch(data_dir, "train")
    hold_events, hold_edges, hold_topics = _read_batch(data_dir, "holdout")
    hold_latent_path = f"{data_dir}/holdout_latent.csv"
    hold_latent = (
        pd.read_csv(hold_latent_path) if os.path.exists(hold_latent_path) else None
    )

    # Fit vocabulary / fill rules on the training batch only.
    train_dedup, train_dedup_report = dedup_events(train_events)
    train_early, _ = filter_early_window(train_dedup)
    builder = FeatureBuilder().fit(train_early)
    aligner = CategoryAligner().fit(train_early)
    encoder = AccountTargetEncoder().fit(train_early, train_topics)

    train_features, train_fill, _ = _prepare_batch(
        train_events, train_edges, builder, aligner, encoder, train_topics, oof=True
    )
    hold_features, hold_fill, alignment_report = _prepare_batch(
        hold_events, hold_edges, builder, aligner, encoder, hold_topics, oof=False
    )

    # Persist deterministic cleaning / alignment evidence.
    train_dedup_report.to_csv(f"{out_dir}/train_dedup_report.csv", index=False)
    train_fill.to_csv(f"{out_dir}/train_fill_log.csv", index=False)
    hold_fill.to_csv(f"{out_dir}/holdout_fill_log.csv", index=False)
    alignment_report.to_csv(f"{out_dir}/encoding_alignment_report.csv", index=False)

    label = train_topics[["topic_id", "true_heat"]]
    train_features = train_features.merge(label, on="topic_id", how="left", validate="one_to_one")
    hold_features = hold_features.merge(
        hold_topics[["topic_id", "true_heat"]], on="topic_id", how="left", validate="one_to_one"
    )

    meta_cols = {"topic_id", "true_heat"}
    base_cols = [c for c in train_features.columns if c not in meta_cols]
    # Guarantee identical column order across batches.
    hold_features = hold_features[["topic_id", "true_heat"] + base_cols]

    # Restricted pairwise cross features, selected on training data only.
    y_train = train_features["true_heat"].reset_index(drop=True)
    kept_pairs, cross_audit = select_cross_features(
        train_features.reset_index(drop=True), y_train, base_cols, seed
    )
    cross_audit.to_csv(f"{out_dir}/cross_feature_selection.csv", index=False)

    train_x = add_cross_columns(train_features, kept_pairs)
    hold_x = add_cross_columns(hold_features, kept_pairs)
    cross_cols = [f"{l}__x__{r}" for l, r in kept_pairs]
    feature_cols = base_cols + cross_cols

    X_train = train_x[feature_cols]
    X_holdout = hold_x[feature_cols]
    y_holdout = hold_x["true_heat"].reset_index(drop=True)

    # Models.
    gbt_result = train_gbt_with_early_stop(X_train, y_train, X_holdout, y_holdout, seed)
    gbt = gbt_result.model
    linear = train_linear_baseline(X_train, y_train, seed)
    low_q, high_q = train_quantile_models(
        X_train, y_train, gbt_result.best_n_estimators, seed
    )

    gbt_pred = gbt.predict(X_holdout)
    linear_pred = linear.predict(X_holdout)
    train_pred = gbt.predict(X_train)

    metrics = pd.DataFrame(
        [
            evaluate("gbt_holdout", y_holdout, gbt_pred),
            evaluate("ridge_linear_baseline_holdout", y_holdout, linear_pred),
            evaluate("gbt_train", y_train, train_pred),
        ]
    )
    metrics["rmse_gain_vs_linear"] = metrics["rmse"] - metrics.loc[
        metrics["model"] == "ridge_linear_baseline_holdout", "rmse"
    ].iloc[0]
    metrics.to_csv(f"{out_dir}/metrics.csv", index=False)

    # Prediction intervals.
    q_intervals = quantile_interval(low_q, high_q, X_holdout)
    resid_intervals = residual_normal_interval(
        (y_train.to_numpy() - train_pred), gbt_pred
    )
    predictions = pd.DataFrame(
        {
            "topic_id": hold_x["topic_id"],
            "true_heat": y_holdout,
            "gbt_prediction": gbt_pred,
            "linear_prediction": linear_pred,
            "abs_error": np.abs(y_holdout.to_numpy() - gbt_pred),
        }
    )
    predictions = pd.concat([predictions, q_intervals, resid_intervals], axis=1)
    predictions.to_csv(f"{out_dir}/predictions.csv", index=False)

    coverage = pd.DataFrame(
        [
            coverage_report(
                y_holdout, q_intervals, "interval_low", "interval_high",
                "quantile_regression_gbt",
            ),
            coverage_report(
                y_holdout, resid_intervals, "resid_interval_low",
                "resid_interval_high", "residual_normal_80pct",
            ),
        ]
    )
    coverage.to_csv(f"{out_dir}/interval_coverage.csv", index=False)

    # Importance from two lenses.
    importance = combined_importance(
        gbt, X_holdout, y_holdout, seed, C.PERM_REPEATS
    )
    importance.to_csv(f"{out_dir}/feature_importance.csv", index=False)

    # Attribution and stability on the holdout batch.
    feature_snapshot = hold_x[["topic_id"] + base_cols]
    worst = attribute_predictions(predictions, feature_snapshot, hold_latent)
    worst.to_csv(f"{out_dir}/worst_error_attribution.csv", index=False)
    tag_summary(worst).to_csv(f"{out_dir}/attribution_tag_summary.csv", index=False)
    train_predictions = pd.DataFrame(
        {
            "topic_id": train_x["topic_id"],
            "true_heat": y_train,
            "gbt_prediction": train_pred,
        }
    )
    stability = stability_check(predictions, feature_snapshot, train_predictions)
    stability.to_csv(f"{out_dir}/batch_stability.csv", index=False)

    # Human-readable summary.
    gbt_metrics = metrics[metrics["model"] == "gbt_holdout"].iloc[0]
    linear_metrics = metrics[metrics["model"] == "ridge_linear_baseline_holdout"].iloc[0]
    lines = [
        "# Heat prediction run summary",
        "",
        f"- seed: {seed}",
        f"- train topics: {len(train_topics)}; holdout topics: {len(hold_topics)}",
        f"- GBT selected iterations (early stop): {gbt_result.best_n_estimators}",
        f"- GBT learning rate: {C.GBT_LR}; max depth: {C.GBT_MAX_DEPTH}; "
        f"min leaf: {C.GBT_MIN_SAMPLES_LEAF}; subsample: {C.GBT_SUBSAMPLE}",
        f"- GBT holdout RMSE: {gbt_metrics['rmse']:.4f}; MAE: {gbt_metrics['mae']:.4f}",
        f"- Ridge linear baseline holdout RMSE: {linear_metrics['rmse']:.4f}; "
        f"MAE: {linear_metrics['mae']:.4f}",
        f"- RMSE gain (linear - GBT): {linear_metrics['rmse'] - gbt_metrics['rmse']:.4f}",
        f"- retained cross features: {len(cross_cols)} / {len(cross_audit)}",
        f"- quantile interval coverage: "
        f"{coverage.iloc[0]['empirical_coverage']:.3f} "
        f"(nominal {coverage.iloc[0]['nominal_coverage']:.2f})",
        "",
        "## Top permutation-importance features",
    ]
    for row in importance.head(10).itertuples():
        lines.append(
            f"- {row.feature}: perm={row.perm_importance_mean:.4f}, "
            f"gain_share={row.split_gain_share:.4f}"
        )
    lines += ["", "## Retained cross features"]
    for col in cross_cols:
        lines.append(f"- {col}")
    lines += ["", "## Worst-case attribution tags"]
    for row in tag_summary(worst).itertuples():
        lines.append(f"- {row.attribution_tag}: {row.case_count}")
    with open(f"{out_dir}/run_summary.md", "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")

    with open(f"{out_dir}/hyperparameters.json", "w", encoding="utf-8") as handle:
        json.dump(
            {
                "seed": seed,
                "gbt": gbt_result.hyperparameters,
                "quantile_models": {
                    "alpha_low": C.QUANTILE_ALPHA_LOW,
                    "alpha_high": C.QUANTILE_ALPHA_HIGH,
                    "n_estimators": gbt_result.best_n_estimators,
                },
                "cross_features_kept": cross_cols,
                "permutation_repeats": C.PERM_REPEATS,
            },
            handle,
            indent=2,
        )

    # Early stopping curves for reproducibility inspection.
    pd.DataFrame(
        {
            "iteration": np.arange(1, len(gbt_result.holdout_score_history) + 1),
            "train_rmse": gbt_result.train_score_history,
            "holdout_rmse": gbt_result.holdout_score_history,
        }
    ).to_csv(f"{out_dir}/early_stop_curve.csv", index=False)

    return {
        "out_dir": out_dir,
        "gbt_rmse": float(gbt_metrics["rmse"]),
        "linear_rmse": float(linear_metrics["rmse"]),
        "best_iterations": gbt_result.best_n_estimators,
        "cross_kept": cross_cols,
    }
