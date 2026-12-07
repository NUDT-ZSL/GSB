"""主流程编排：生成数据 -> 特征 -> 预处理 -> 模型 -> 校准 -> 决策 -> 持久化/报告。"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import config, reporting
from .calibration import fit_isotonic
from .decision import (
    POLICIES, build_policy_frame, compare_policies, critical_cells,
    search_optimal_threshold, stable_ranking,
)
from .features import build_feature_table
from .modeling import train_and_score
from .persistence import persist_all
from .preprocess import fit_transform
from .synthetic import generate, load_waveforms


def run(seed: int = config.SEED, n_cells: int = config.N_CELLS,
        n_cycles: int = config.N_CYCLES, regenerate: bool = True) -> dict:
    config.ensure_dirs()
    if regenerate:
        gen = generate(seed=seed, n_cells=n_cells, n_cycles=n_cycles)
    else:
        gen = {
            "cells": pd.read_csv(config.CELLS_CSV),
            "segments": pd.read_csv(config.SEGMENTS_CSV),
            "cost": pd.read_csv(config.COST_CSV),
            "meta": json.loads(config.META_JSON.read_text(encoding="utf-8")),
        }
    cells_df = gen["cells"].sort_values("cell_id", kind="mergesort").reset_index(drop=True)
    segments_df = gen["segments"]
    meta = gen["meta"]
    waveforms = load_waveforms()
    waveforms = {cid: waveforms[cid] for cid in cells_df.cell_id}

    feature_df, fallback_flags = build_feature_table(waveforms, n_cycles)
    matrix, prep = fit_transform(feature_df)

    labels = cells_df.true_label.to_numpy(dtype=int)
    confirmed = cells_df.confirmed.to_numpy(dtype=int)
    model_art = train_and_score(matrix, labels, confirmed)
    calib = fit_isotonic(model_art.raw_prob, labels, model_art.test_idx)

    cost_search = search_optimal_threshold(calib.calibrated_prob, labels)
    raw_cost_search = search_optimal_threshold(model_art.raw_prob, labels)

    policy_frame = build_policy_frame(
        cells_df.cell_id.to_numpy(), labels,
        model_art.raw_prob, calib.calibrated_prob, cost_search)
    ranking = stable_ranking(cells_df.cell_id.to_numpy(), calib.calibrated_prob)
    comparison = compare_policies(policy_frame, cost_search)
    critical = critical_cells(policy_frame, cost_search)

    _write_outputs(feature_df, fallback_flags, prep, model_art, calib,
                   cost_search, raw_cost_search, policy_frame, ranking,
                   comparison, critical, cells_df)

    persist_all(config.DB_PATH, config.BATCH_ID, meta, cells_df, segments_df,
                feature_df, fallback_flags, prep, model_art, calib,
                cost_search, policy_frame, comparison, raw_cost_search)

    reporting.plot_roc(model_art, config.REPORT_DIR / "roc_curve.png")
    reporting.plot_probability_histogram(
        model_art, labels, config.REPORT_DIR / "probability_histogram.png")
    reporting.plot_calibration(calib, config.REPORT_DIR / "calibration_curve.png")
    reporting.plot_cost_grid(cost_search, config.REPORT_DIR / "cost_grid.png")
    reporting.write_markdown_report(
        config.REPORT_DIR / "summary.md", model_art, calib, cost_search,
        raw_cost_search, policy_frame, ranking, comparison, prep, len(cells_df))

    return {
        "cells_df": cells_df, "feature_df": feature_df, "prep": prep,
        "model_art": model_art, "calib": calib, "cost_search": cost_search,
        "raw_cost_search": raw_cost_search, "policy_frame": policy_frame,
        "ranking": ranking, "comparison": comparison, "critical": critical,
    }


def _write_outputs(feature_df, fallback_flags, prep, model_art, calib,
                   cost_search, raw_cost_search, policy_frame, ranking,
                   comparison, critical, cells_df) -> None:
    feature_out = feature_df.merge(fallback_flags, on="cell_id", how="left")
    feature_out.to_csv(config.RESULT_DIR / "features.csv", index=False)

    prob_cols = ["cell_id", "true_label", "raw_prob", "calibrated_prob"]
    prob_cols += [f"{p}_decision" for p in POLICIES] + [f"{p}_threshold" for p in POLICIES]
    policy_frame[prob_cols].to_csv(config.RESULT_DIR / "probabilities.csv", index=False)
    ranking.to_csv(config.RESULT_DIR / "ranking.csv", index=False)
    comparison.to_csv(config.RESULT_DIR / "policy_comparison.csv", index=False)
    critical.to_csv(config.RESULT_DIR / "critical_cells.csv", index=False)

    reporting.calibration_bias_df(calib).to_csv(
        config.RESULT_DIR / "calibration_bins.csv", index=False)
    pd.DataFrame(prep.to_records()).to_csv(
        config.RESULT_DIR / "preprocess_params.csv", index=False)
    pd.DataFrame(prep.dropped_pairs).to_csv(
        config.RESULT_DIR / "redundancy_pairs.csv", index=False)
    from .decision import total_expected_cost

    raw_cost_on_grid = np.array([
        total_expected_cost(model_art.raw_prob,
                            cells_df.true_label.to_numpy(dtype=int), t)
        for t in cost_search.grid])
    pd.DataFrame({"threshold": cost_search.grid,
                  "expected_cost_calibrated": cost_search.grid_cost,
                  "expected_cost_raw": raw_cost_on_grid}).to_csv(
        config.RESULT_DIR / "cost_grid.csv", index=False)

    hist_rows = []
    for r in model_art.histogram["rows"]:
        hist_rows.append({"scope": "holdout", **r})
    pd.DataFrame(hist_rows).to_csv(
        config.RESULT_DIR / "probability_histogram.csv", index=False)

    summary = {
        "batch_id": config.BATCH_ID,
        "holdout_auc": model_art.test_auc,
        "train_auc": model_art.train_auc,
        "raw_ece": calib.raw_ece,
        "calibrated_ece": calib.calibrated_ece,
        "cost_optimal_threshold": cost_search.threshold,
        "expected_total_cost": cost_search.expected_total_cost,
        "realized_total_cost": cost_search.realized_total_cost,
        "confusion": cost_search.confusion,
        "cw_fdr": cost_search.cw_fdr,
        "inspect_counts": {p: int(policy_frame[f"{p}_decision"].sum()) for p in POLICIES},
        "kept_features": prep.kept_features,
    }
    with open(config.RESULT_DIR / "run_summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
