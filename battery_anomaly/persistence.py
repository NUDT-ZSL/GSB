"""SQLite 本地持久化：特征、概率、校准参数、处置结论与阈值口径。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from .calibration import CalibrationArtifacts, isotonic_knots
from .decision import (
    POLICIES, ThresholdSearch, confusion, cost_weighted_fdr,
    decisions_at, realized_cost, total_expected_cost,
)
from .modeling import ModelArtifacts
from .preprocess import PreprocessResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS batch_meta (
    batch_id TEXT PRIMARY KEY,
    seed INTEGER,
    n_cells INTEGER,
    n_cycles INTEGER,
    cost_fp REAL,
    cost_fn REAL,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS cells (
    batch_id TEXT, cell_id TEXT, true_label INTEGER, confirmed INTEGER,
    severity REAL, capacity_ah_nominal REAL,
    PRIMARY KEY (batch_id, cell_id)
);
CREATE TABLE IF NOT EXISTS segment_index (
    batch_id TEXT, cell_id TEXT, cycle INTEGER, segment TEXT,
    n_samples INTEGER, duration_min REAL,
    PRIMARY KEY (batch_id, cell_id, cycle, segment)
);
CREATE TABLE IF NOT EXISTS features (
    batch_id TEXT, cell_id TEXT, feature_name TEXT, feature_value REAL,
    fallback_used INTEGER, fill_value REAL, kept INTEGER, kept_order INTEGER,
    PRIMARY KEY (batch_id, cell_id, feature_name)
);
CREATE TABLE IF NOT EXISTS preprocess_params (
    batch_id TEXT, feature_name TEXT, median REAL, iqr REAL,
    near_zero_variance INTEGER, kept INTEGER, kept_order INTEGER,
    PRIMARY KEY (batch_id, feature_name)
);
CREATE TABLE IF NOT EXISTS redundancy_pairs (
    batch_id TEXT, kept_feature TEXT, dropped_feature TEXT, abs_corr REAL,
    PRIMARY KEY (batch_id, dropped_feature)
);
CREATE TABLE IF NOT EXISTS predictions (
    batch_id TEXT, cell_id TEXT, split_group TEXT,
    raw_prob REAL, calibrated_prob REAL,
    PRIMARY KEY (batch_id, cell_id)
);
CREATE TABLE IF NOT EXISTS calibration_knots (
    batch_id TEXT, knot_order INTEGER, raw_prob REAL, calibrated_prob REAL,
    PRIMARY KEY (batch_id, knot_order)
);
CREATE TABLE IF NOT EXISTS calibration_bins (
    batch_id TEXT, scope TEXT, bin_lo REAL, bin_hi REAL, count INTEGER,
    mean_pred REAL, observed_rate REAL, bias REAL, abs_bias REAL,
    PRIMARY KEY (batch_id, scope, bin_lo)
);
CREATE TABLE IF NOT EXISTS cost_thresholds (
    batch_id TEXT, policy TEXT, probability_kind TEXT, threshold REAL,
    expected_total_cost REAL, realized_total_cost REAL,
    tp INTEGER, fp INTEGER, fn INTEGER, tn INTEGER,
    cw_fdr REAL, fdr REAL,
    PRIMARY KEY (batch_id, policy)
);
CREATE TABLE IF NOT EXISTS decisions (
    batch_id TEXT, cell_id TEXT, policy TEXT, decision INTEGER,
    routing TEXT, probability REAL, threshold REAL, change_source TEXT,
    PRIMARY KEY (batch_id, cell_id, policy)
);
CREATE TABLE IF NOT EXISTS evaluation (
    batch_id TEXT, metric TEXT, scope TEXT, value REAL,
    PRIMARY KEY (batch_id, metric, scope)
);
"""


def connect(db_path: Path | str = config.DB_PATH) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def reset_batch(conn: sqlite3.Connection, batch_id: str) -> None:
    for table in ("batch_meta", "cells", "segment_index", "features",
                  "preprocess_params", "redundancy_pairs", "predictions",
                  "calibration_knots", "calibration_bins", "cost_thresholds",
                  "decisions", "evaluation"):
        conn.execute(f"DELETE FROM {table} WHERE batch_id = ?", (batch_id,))


def persist_all(db_path, batch_id: str, meta: dict, cells_df: pd.DataFrame,
                segments_df: pd.DataFrame, feature_df: pd.DataFrame,
                fallback_flags: pd.DataFrame, prep: PreprocessResult,
                model_art: ModelArtifacts, calib: CalibrationArtifacts,
                cost_search: ThresholdSearch, policy_frame: pd.DataFrame,
                comparison: pd.DataFrame, raw_cost_search: ThresholdSearch) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        reset_batch(conn, batch_id)
        cur = conn.cursor()
        cur.execute("INSERT INTO batch_meta VALUES (?,?,?,?,?,?,?)",
                    (batch_id, meta["seed"], meta["n_cells"], meta["n_cycles"],
                     config.COST_FP, config.COST_FN,
                     f"seed:{meta['seed']}:deterministic"))
        cur.executemany(
            "INSERT INTO cells VALUES (?,?,?,?,?,?)",
            cells_df[["batch_id", "cell_id", "true_label", "confirmed",
                      "severity", "capacity_ah_nominal"]].itertuples(index=False, name=None))
        cur.executemany(
            "INSERT INTO segment_index VALUES (?,?,?,?,?,?)",
            segments_df[["batch_id", "cell_id", "cycle", "segment",
                         "n_samples", "duration_min"]].itertuples(index=False, name=None))

        prep_records = {r["feature"]: r for r in prep.to_records()}
        for _, row in feature_df.iterrows():
            for name in config.FEATURE_NAMES:
                flag_row = fallback_flags.loc[fallback_flags.cell_id == row.cell_id].iloc[0]
                pr = prep_records[name]
                cur.execute(
                    "INSERT INTO features VALUES (?,?,?,?,?,?,?,?)",
                    (batch_id, row.cell_id, name, float(row[name]),
                     int(flag_row[f"{name}_fallback"]),
                     float(flag_row[f"{name}_fill_value"]),
                     pr["kept"], pr["kept_order"]))
        for name in config.FEATURE_NAMES:
            pr = prep_records[name]
            cur.execute("INSERT INTO preprocess_params VALUES (?,?,?,?,?,?,?)",
                        (batch_id, name, pr["median"], pr["iqr"],
                         pr["near_zero_variance"], pr["kept"], pr["kept_order"]))
        cur.executemany(
            "INSERT INTO redundancy_pairs VALUES (?,?,?,?)",
            [(batch_id, p["kept_feature"], p["dropped_feature"], p["abs_corr"])
             for p in prep.dropped_pairs])

        split = np.array(["train" if i in set(model_art.train_idx.tolist()) else "holdout"
                          for i in range(len(cells_df))])
        for i, row in cells_df.reset_index(drop=True).iterrows():
            cur.execute("INSERT INTO predictions VALUES (?,?,?,?,?)",
                        (batch_id, row.cell_id, split[i],
                         float(model_art.raw_prob[i]),
                         float(calib.calibrated_prob[i])))

        knots = isotonic_knots(calib.calibrator)
        cur.executemany(
            "INSERT INTO calibration_knots VALUES (?,?,?,?)",
            [(batch_id, k, float(x), float(y)) for k, (x, y) in enumerate(knots)])
        for scope, table in (("raw", calib.raw_table), ("calibrated", calib.cal_table)):
            cur.executemany(
                "INSERT INTO calibration_bins VALUES (?,?,?,?,?,?,?,?,?)",
                [(batch_id, scope, r["bin_lo"], r["bin_hi"], r["count"],
                  r["mean_pred"], r["observed_rate"], r["bias"], r["abs_bias"])
                 for r in table])

        threshold_rows = [
            ("raw_fixed", "raw_prob", config.FIXED_THRESHOLD,
             model_art.raw_prob, raw_cost_search),
            ("calibrated_fixed", "calibrated_prob", config.FIXED_THRESHOLD,
             calib.calibrated_prob,
             _fixed_threshold_search(calib, model_art, cells_df)),
            ("cost_optimal", "calibrated_prob", cost_search.threshold,
             calib.calibrated_prob, cost_search),
        ]
        labels = cells_df.true_label.to_numpy(dtype=int)
        for policy, kind, threshold, policy_prob, search in threshold_rows:
            cm = confusion(labels, decisions_at(policy_prob, threshold))
            cur.execute("INSERT INTO cost_thresholds VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (batch_id, policy, kind, threshold,
                         total_expected_cost(policy_prob, labels, threshold),
                         realized_cost(cm),
                         cm["tp"], cm["fp"], cm["fn"], cm["tn"],
                         cost_weighted_fdr(cm)["cw_fdr"],
                         cost_weighted_fdr(cm)["fdr"]))

        reason_map = dict(zip(comparison.cell_id, comparison.change_source))
        for _, row in policy_frame.iterrows():
            for policy in POLICIES:
                prob_kind = "raw_prob" if policy == "raw_fixed" else "calibrated_prob"
                dec = int(row[f"{policy}_decision"])
                cur.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?)",
                            (batch_id, row.cell_id, policy, dec,
                             "送检观察" if dec == 1 else "继续服役",
                             float(row[prob_kind]), float(row[f"{policy}_threshold"]),
                             reason_map[row.cell_id]))

        metrics = [
            ("roc_auc", "train", model_art.train_auc),
            ("roc_auc", "holdout", model_art.test_auc),
            ("ece", "raw", calib.raw_ece),
            ("ece", "calibrated", calib.calibrated_ece),
            ("mce", "raw", calib.raw_mce),
            ("mce", "calibrated", calib.calibrated_mce),
        ]
        cur.executemany("INSERT INTO evaluation VALUES (?,?,?,?)",
                        [(batch_id, m, s, float(v)) for m, s, v in metrics])
        conn.commit()
    finally:
        conn.close()


def _fixed_threshold_search(calib: CalibrationArtifacts, model_art: ModelArtifacts,
                            cells_df: pd.DataFrame):
    from .decision import confusion, cost_weighted_fdr, realized_cost
    labels = cells_df.true_label.to_numpy()
    dec = (calib.calibrated_prob >= config.FIXED_THRESHOLD).astype(int)
    cm = confusion(labels, dec)
    cw = cost_weighted_fdr(cm)

    class _S:
        pass

    s = _S()
    s.confusion = cm
    s.cw_fdr = cw
    s.realized_total_cost = realized_cost(cm)
    s.threshold = config.FIXED_THRESHOLD
    return s


def query_cell(db_path, batch_id: str, cell_id: str) -> dict:
    conn = connect(db_path)
    try:
        tables = {}
        for table in ("cells", "features", "predictions", "decisions"):
            tables[table] = pd.read_sql_query(
                f"SELECT * FROM {table} WHERE batch_id=? AND cell_id=?",
                conn, params=(batch_id, cell_id))
        return tables
    finally:
        conn.close()
