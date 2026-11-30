"""End-to-end RUL pipeline orchestration (deterministic, CLI-driven)."""
import argparse
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from . import attribution, calibrate, data_gen
from . import features as feat_mod
from . import models, prioritize, splitting
from .config import Config


def _write_csv(df: pd.DataFrame, path: Path, cfg: Config):
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, float_format=cfg.float_fmt)


def run(cfg: Config, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"config": asdict(cfg), "steps": {}}

    # 1. deterministic synthetic data
    sensors, events = data_gen.generate(cfg)
    _write_csv(sensors, out_dir / "data" / "sensors.csv", cfg)
    _write_csv(events, out_dir / "data" / "events.csv", cfg)
    meta["steps"]["data"] = {
        "n_units": int(events.shape[0]),
        "n_failed": int((events["censored"] == 0).sum()),
        "n_censored": int(events["censored"].sum()),
        "n_sensor_rows": int(sensors.shape[0]),
    }

    # 2. causal windows + grouped split
    windows = splitting.make_windows(events, cfg)
    split_of = splitting.assign_splits(events, cfg)
    win_df, per_unit, per_split = splitting.build_manifest(windows, split_of)
    _write_csv(per_unit, out_dir / "splits" / "manifest_by_unit.csv", cfg)
    _write_csv(per_split, out_dir / "splits" / "manifest_by_split.csv", cfg)
    units_with_windows = set(windows["unit_id"].unique())
    short_history = sorted(set(events["unit_id"]) - units_with_windows)
    meta["steps"]["split"] = {
        "n_windows": int(windows.shape[0]),
        "short_history_excluded_units": short_history,
        "note": "units (not windows) are assigned to splits; window "
                "features only use readings with time_h <= window_end_h",
    }

    # 3. features
    feats = feat_mod.build_features(windows, sensors, cfg)
    split_series = win_df["split"]
    feats_filled, medians = feat_mod.impute_with_train_median(feats, split_series)
    feat_cols = list(feats.columns)
    _write_csv(pd.DataFrame({"feature": feat_cols,
                             "train_median": medians[feat_cols].to_numpy()}),
               out_dir / "features" / "imputation_medians.csv", cfg)
    meta["steps"]["features"] = {
        "n_features": len(feat_cols),
        "missing_indicator_columns": [f"{c}_missing" for c in feat_mod.CHANNELS],
        "policy": "channel stats NaN -> train-split median + missing "
                  "indicator; channels resampled to a unified "
                  f"{cfg.grid_step_h:.0f}h grid before aggregation",
    }

    X = feats_filled.to_numpy()
    y = win_df["rul_h"].to_numpy()
    split_arr = split_series.to_numpy()
    train_mask = split_arr == "train"
    val_mask = split_arr == "val"
    test_mask = split_arr == "test"

    # 4. model comparison on the grouped validation split
    grouped_tbl, _ = models.evaluate_point_models(
        X[train_mask], y[train_mask], X[val_mask], y[val_mask], cfg,
        "grouped_val")
    # naive random window split (reference only: leaks unit information)
    rng = np.random.default_rng(cfg.seed + 2)
    pool = np.where(train_mask | val_mask)[0]
    perm = rng.permutation(pool)
    cut = int(len(perm) * 0.75)
    rand_tbl, _ = models.evaluate_point_models(
        X[perm[:cut]], y[perm[:cut]], X[perm[cut:]], y[perm[cut:]], cfg,
        "random_window_split_reference_only")
    comparison = pd.concat([grouped_tbl, rand_tbl], ignore_index=True)
    _write_csv(comparison, out_dir / "models" / "model_comparison.csv", cfg)

    grouped_only = comparison[comparison["eval_split"] == "grouped_val"]
    best_name = grouped_only.sort_values("mae_h").iloc[0]["model"]
    (out_dir / "models").mkdir(parents=True, exist_ok=True)
    (out_dir / "models" / "selected_model.txt").write_text(
        f"selected={best_name}\n"
        "criterion=lowest MAE on the grouped (unit-disjoint) validation "
        "split; the random window split is reported for reference only "
        "and is NOT used for selection because it leaks unit-level "
        "information across train/eval.\n")
    meta["steps"]["selection"] = {"selected_model": best_name,
                                  "criterion": "min grouped_val mae_h"}

    # 5. quantile models
    quantile_models = {}
    base_cols = ["unit_id", "window_end_h", "age_h", "rul_h", "regime", "censored"]
    val_pred = win_df.loc[val_mask, base_cols].copy()
    for q, col in zip(cfg.quantiles, models.quantile_columns(cfg.quantiles)):
        m = models.make_quantile_model(cfg, q)
        m.fit(X[train_mask], y[train_mask])
        quantile_models[col] = m
        val_pred[col] = m.predict(X[val_mask])
    val_pred = models.enforce_monotonic(val_pred, cfg.quantiles)

    test_pred = win_df.loc[test_mask, base_cols].copy()
    for col, m in quantile_models.items():
        test_pred[col] = m.predict(X[test_mask])
    test_pred = models.enforce_monotonic(test_pred, cfg.quantiles)
    test_pred["point_pred_h"] = test_pred[models.quantile_columns(cfg.quantiles)[1]]

    # 6. calibration fitted on validation, applied to holdout
    shifts = calibrate.fit_quantile_shifts(y[val_mask], val_pred, cfg.quantiles)
    _write_csv(pd.DataFrame({"quantile_col": list(shifts),
                             "shift_h": list(shifts.values())}),
               out_dir / "calibration" / "quantile_shifts.csv", cfg)
    val_pred = calibrate.apply_shifts(val_pred, shifts, cfg.quantiles)
    test_pred = calibrate.apply_shifts(test_pred, shifts, cfg.quantiles)

    cov = pd.concat([
        calibrate.coverage_table(y[test_mask], test_pred, cfg.quantiles,
                                 "", "holdout_before_calibration"),
        calibrate.coverage_table(y[test_mask], test_pred, cfg.quantiles,
                                 "_cal", "holdout_after_calibration"),
        calibrate.coverage_table(y[val_mask], val_pred, cfg.quantiles,
                                 "_cal", "validation_after_calibration"),
    ], ignore_index=True)
    _write_csv(cov, out_dir / "calibration" / "coverage_report.csv", cfg)

    binned = pd.concat([
        calibrate.binned_report(y[test_mask],
                                test_pred["point_pred_h"].to_numpy(),
                                test_pred["age_h"].to_numpy(), test_pred,
                                cfg.quantiles, "", cfg.runtime_bin_edges,
                                "holdout_before_calibration"),
        calibrate.binned_report(y[test_mask],
                                test_pred["point_pred_h"].to_numpy(),
                                test_pred["age_h"].to_numpy(), test_pred,
                                cfg.quantiles, "_cal", cfg.runtime_bin_edges,
                                "holdout_after_calibration"),
    ], ignore_index=True)
    _write_csv(binned, out_dir / "calibration" / "coverage_by_runtime_bin.csv", cfg)
    _write_csv(test_pred, out_dir / "predictions" / "holdout_predictions.csv", cfg)
    _write_csv(val_pred, out_dir / "predictions" / "validation_predictions.csv", cfg)

    # 7. maintenance priority (holdout failed units + censored units)
    cen_mask = split_arr == "censored"
    cen_pred = win_df.loc[cen_mask, base_cols].copy()
    for col, m in quantile_models.items():
        cen_pred[col] = m.predict(X[cen_mask])
    cen_pred = models.enforce_monotonic(cen_pred, cfg.quantiles)
    cen_pred = calibrate.apply_shifts(cen_pred, shifts, cfg.quantiles)
    priority_input = pd.concat([test_pred, cen_pred], ignore_index=True)
    priority = prioritize.build_priority_list(priority_input, cfg.quantiles)
    _write_csv(priority, out_dir / "priority" / "priority_list.csv", cfg)

    # 8. attribution for worst holdout units
    unit_err = attribution.unit_error_table(test_pred)
    _write_csv(unit_err, out_dir / "attribution" / "unit_error_ranking.csv", cfg)
    top_units = unit_err.head(cfg.top_k_attribution)["unit_id"].tolist()
    drivers = []
    window_units = win_df["unit_id"].to_numpy()
    for unit in top_units:
        drivers.append(attribution.driver_features(
            unit, feats_filled, window_units, train_mask,
            cfg.n_driver_features))
        evo = attribution.error_evolution(test_pred, unit)
        _write_csv(evo, out_dir / "attribution" / f"{unit}_error_evolution.csv", cfg)
    _write_csv(pd.concat(drivers, ignore_index=True),
               out_dir / "attribution" / "top_units_driver_features.csv", cfg)
    meta["steps"]["attribution"] = {"top_units": top_units}

    meta_path = out_dir / "run_metadata.json"
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False,
                                    default=str))
    return meta


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Deterministic RUL estimation pipeline")
    parser.add_argument("--seed", type=int, default=42,
                        help="global random seed (default: 42)")
    parser.add_argument("--out", type=str, default="outputs",
                        help="output directory (default: outputs)")
    args = parser.parse_args(argv)
    cfg = Config(seed=args.seed)
    meta = run(cfg, Path(args.out))
    sel = meta["steps"]["selection"]["selected_model"]
    print(f"pipeline finished: out={args.out} selected_model={sel} "
          f"windows={meta['steps']['split']['n_windows']}")
