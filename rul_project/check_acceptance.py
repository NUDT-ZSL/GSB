#!/usr/bin/env python3
"""Acceptance checks for the RUL pipeline.

Usage: python check_acceptance.py [--out outputs] [--skip-rerun]

Verifies:
  1. grouped split: train/val/test unit sets are mutually disjoint;
  2. causality: every labelled window ends before its unit's failure;
  3. quantile monotonicity: q10 <= q50 <= q90 (raw and calibrated);
  4. coverage report: prints per-quantile coverage before/after
     calibration on the grouped holdout;
  5. reproducibility: re-runs the pipeline into a second directory and
     requires byte-identical outputs (unless --skip-rerun).
"""
import argparse
import filecmp
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def check_split_disjoint(out: Path) -> bool:
    manifest = pd.read_csv(out / "splits" / "manifest_by_unit.csv")
    sets = {s: set(g["unit_id"]) for s, g in manifest.groupby("split")}
    labelled = [sets[s] for s in ("train", "val", "test")]
    ok = (labelled[0].isdisjoint(labelled[1])
          and labelled[0].isdisjoint(labelled[2])
          and labelled[1].isdisjoint(labelled[2]))
    print(f"[{'OK' if ok else 'FAIL'}] grouped split: train/val/test unit "
          f"sets disjoint "
          f"(n={len(labelled[0])}/{len(labelled[1])}/{len(labelled[2])})")
    return ok


def check_causality(out: Path) -> bool:
    events = pd.read_csv(out / "data" / "events.csv")
    pred = pd.read_csv(out / "predictions" / "holdout_predictions.csv")
    merged = pred.merge(events[["unit_id", "failure_h"]], on="unit_id")
    ok = bool((merged["window_end_h"] < merged["failure_h"]).all())
    print(f"[{'OK' if ok else 'FAIL'}] causality: all holdout windows end "
          f"strictly before failure (labels never use future readings)")
    return ok


def check_monotonic(out: Path) -> bool:
    pred = pd.read_csv(out / "predictions" / "holdout_predictions.csv")
    ok = True
    for suffix in ("", "_cal"):
        cols = [f"q10{suffix}", f"q50{suffix}", f"q90{suffix}"]
        arr = pred[cols].to_numpy()
        good = bool((np.diff(arr, axis=1) >= -1e-9).all())
        ok = ok and good
        tag = "calibrated" if suffix else "raw"
        print(f"[{'OK' if good else 'FAIL'}] quantile monotonicity ({tag}): "
              f"q10 <= q50 <= q90 for all windows")
    return ok


def show_coverage(out: Path) -> bool:
    cov = pd.read_csv(out / "calibration" / "coverage_report.csv")
    hold = cov[cov["eval_split"].str.startswith("holdout")]
    print("      holdout coverage by quantile (nominal vs empirical):")
    for _, r in hold.iterrows():
        print(f"        {r['eval_split']:32s} {r['kind']:18s} "
              f"nominal={r['nominal']:.3f} coverage={r['coverage']:.3f}")
    return True


def check_reproducible(out: Path) -> bool:
    from rul.pipeline import main
    rerun = out.parent / (out.name + "_acceptance_rerun")
    if rerun.exists():
        shutil.rmtree(rerun)
    main(["--out", str(rerun)])
    ok = True
    for path in sorted(out.rglob("*")):
        if path.is_file():
            rel = path.relative_to(out)
            other = rerun / rel
            if not other.exists() or not filecmp.cmp(path, other,
                                                     shallow=False):
                print(f"[FAIL] reproducibility: {rel} differs")
                ok = False
    print(f"[{'OK' if ok else 'FAIL'}] reproducibility: re-run outputs are "
          f"byte-identical")
    shutil.rmtree(rerun)
    return ok


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="outputs")
    parser.add_argument("--skip-rerun", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)
    results = [check_split_disjoint(out), check_causality(out),
               check_monotonic(out), show_coverage(out)]
    if not args.skip_rerun:
        results.append(check_reproducible(out))
    if not all(results):
        sys.exit(1)
    print("all acceptance checks passed")


if __name__ == "__main__":
    main()
