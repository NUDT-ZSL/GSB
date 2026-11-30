"""Deterministic acceptance checks for the heat-prediction pipeline.

Run with:
    python tests/acceptance_test.py

The script uses small batches so it finishes quickly while exercising every
requirement: deterministic generation, de-duplication rule, feature build,
cross-feature selection, GBT-vs-linear gain, interval coverage, and byte-level
reproducibility of every artifact under a fixed seed.
"""

from __future__ import annotations

import filecmp
import hashlib
import os
import shutil
import sys

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from heat_prediction import config as C
from heat_prediction.cli import main
from heat_prediction.data_gen import generate_batch
from heat_prediction.dedup import dedup_events, filter_early_window


SEED = 42
ROOT = "/tmp/hp_acceptance"


def _specs():
    train = C.BatchSpec(
        name="train", n_topics=40, use_aliases=False, inject_unknown=False,
        cold_fraction=0.08, missing_fraction=0.05, burst_fraction=0.12,
        duplicate_fraction=0.05, seed=SEED,
    )
    hold = C.BatchSpec(
        name="holdout", n_topics=30, use_aliases=True, inject_unknown=True,
        cold_fraction=0.18, missing_fraction=0.10, burst_fraction=0.15,
        duplicate_fraction=0.05, seed=SEED + 1,
    )
    return train, hold


def _file_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def check(condition: bool, message: str, failures: list[str]) -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {message}")
    if not condition:
        failures.append(message)


def main_test() -> int:
    failures: list[str] = []
    shutil.rmtree(ROOT, ignore_errors=True)
    train_spec, hold_spec = _specs()

    # 1. Deterministic data generation.
    events_a, edges_a, topics_a = generate_batch(train_spec)
    events_b, _, topics_b = generate_batch(train_spec)
    check(
        events_a.equals(events_b) and topics_a.equals(topics_b),
        "fixed-seed data generation is reproducible",
        failures,
    )
    check(len(events_a["event_id"].unique()) < len(events_a),
          "duplicate events were injected", failures)

    # 2. De-duplication and window boundary rule.
    deduped, report = dedup_events(events_a)
    check(report["duplicates_removed"].sum() == len(events_a) - len(deduped),
          "dedup report reconciles removed rows", failures)
    check(deduped["event_id"].is_unique, "dedup leaves unique event ids", failures)
    early, _ = filter_early_window(deduped)
    origins = early.groupby("topic_id")["ts_hour"].min()
    merged = early.merge(origins.rename("t0"), on="topic_id")
    check(
        ((merged["ts_hour"] - merged["t0"]) <= C.EARLY_WINDOW_HOURS + 1e-9).all(),
        "early window keeps only events within [t0, t0+6h]",
        failures,
    )

    # 3. End-to-end CLI twice for artifact reproducibility.
    run_one = os.path.join(ROOT, "run1")
    run_two = os.path.join(ROOT, "run2")
    main([
        "all", "--data-dir", os.path.join(ROOT, "data"),
        "--out-dir", run_one, "--seed", str(SEED),
        "--train-topics", "40", "--holdout-topics", "30",
    ])
    main([
        "all", "--data-dir", os.path.join(ROOT, "data2"),
        "--out-dir", run_two, "--seed", str(SEED),
        "--train-topics", "40", "--holdout-topics", "30",
    ])

    comparable = [
        "metrics.csv",
        "feature_importance.csv",
        "cross_feature_selection.csv",
        "predictions.csv",
        "interval_coverage.csv",
        "worst_error_attribution.csv",
        "batch_stability.csv",
        "hyperparameters.json",
    ]
    for name in comparable:
        same = filecmp.cmp(
            os.path.join(run_one, name), os.path.join(run_two, name), shallow=False
        )
        check(same, f"artifact reproducible across runs: {name}", failures)

    # 4. GBT beats the linear baseline and metrics are sane.
    metrics = pd.read_csv(os.path.join(run_one, "metrics.csv"))
    gbt = metrics[metrics["model"] == "gbt_holdout"].iloc[0]
    ridge = metrics[metrics["model"] == "ridge_linear_baseline_holdout"].iloc[0]
    check(gbt["rmse"] < ridge["rmse"], "GBT RMSE beats ridge baseline", failures)
    check(gbt["mae"] < ridge["mae"], "GBT MAE beats ridge baseline", failures)
    check(0.0 <= gbt["rmse"] <= 0.25, "GBT RMSE within expected tolerance", failures)

    # 5. Cross-feature cap and explicit rejection reasons.
    cross = pd.read_csv(os.path.join(run_one, "cross_feature_selection.csv"))
    check((cross["decision"] == "kept").sum() <= C.MAX_CROSS_FEATURES,
          "retained cross features respect the cap", failures)
    check(cross["decision"].str.startswith("rejected").any(),
          "rejected cross combinations carry an explicit reason", failures)

    # 6. Interval coverage and two-lens importance output.
    coverage = pd.read_csv(os.path.join(run_one, "interval_coverage.csv"))
    check({"quantile_regression_gbt", "residual_normal_80pct"}.issubset(
        set(coverage["interval_method"])), "both interval methods reported", failures)
    qcov = coverage[coverage["interval_method"] == "quantile_regression_gbt"].iloc[0]
    check(0.45 <= qcov["empirical_coverage"] <= 1.0,
          "quantile interval empirical coverage in plausible range", failures)

    importance = pd.read_csv(os.path.join(run_one, "feature_importance.csv"))
    check(
        {"perm_importance_mean", "split_gain_share", "is_cross_feature"}.issubset(
            importance.columns
        ),
        "importance table carries both permutation and split-gain lenses",
        failures,
    )

    # 7. Holdout batch produced unmapped-category alignment evidence.
    alignment = pd.read_csv(os.path.join(run_one, "encoding_alignment_report.csv"))
    check(len(alignment) > 0, "holdout encoding drift was captured", failures)

    print("\n%s" % ("ALL CHECKS PASSED" if not failures else f"{len(failures)} FAILURES"))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main_test())
