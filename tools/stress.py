#!/usr/bin/env python3
"""Multi-seed statistical/performance stress test for the review kernel."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from generate_dataset import generate
from evaluate import run_kernel, group_index


def assess(result: dict, truth: dict, drift_expected: bool) -> dict:
    v = result["validation"]
    groups = group_index(result)
    truth_groups = {(g["batch_id"], g["group_id"]): g for g in truth["groups"]}
    bias_truth = {key for key, g in truth_groups.items() if g["bias_kind"]}
    bias_found = {key for key, g in groups.items() if g["bias"]["detected"]}
    direction_ok = 0
    for key in bias_truth:
        kg = groups.get(key)
        tg = truth_groups[key]
        if kg and kg["bias"]["direction"] == tg["bias_direction"]:
            direction_ok += 1
    bias_fp_batches = {
        b for (b, _) in bias_found if b not in {bb for bb, _ in bias_truth}
    }
    drift_batches = {
        b["batch_id"] for b in result["batches"] if b["drift"]["detected"]
    }
    onset_ok = None
    if drift_expected:
        onset_ok = any(
            b["drift"]["detected"]
            and b["drift"]["first_batch"] == truth["drift"]["onset_batch"]
            and b["drift"]["direction"] == truth["drift"]["direction"]
            for b in result["batches"]
        )
    return {
        "over_0_5pp": v["groups_over_deviation_limit"],
        "coverage": v["coverage_ratio"],
        "width_ratio": v["mean_width_ratio"],
        "merge_delta_pp": v["max_merge_delta_pp"],
        "bias_truth": len(bias_truth),
        "bias_direction_ok": direction_ok,
        "bias_fp_batches": len(bias_fp_batches),
        "batch_count": len(result["batches"]),
        "drift_batches": len(drift_batches),
        "drift_onset_ok": onset_ok,
        "drift_fp_batches": (
            len([b for b in drift_batches if b < truth["drift"]["onset_batch"]])
            if drift_expected
            else len(drift_batches)
        ),
        "rps": result["timing"]["records_per_second"],
        "rss_mib": result["timing"]["peak_rss_mib"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, default=Path("build2/peak_review"))
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--no-drift", action="store_true")
    args = parser.parse_args()

    summaries = []
    with tempfile.TemporaryDirectory(prefix="gsb-stress-") as tmp:
        root = Path(tmp)
        for seed in range(1, args.seeds + 1):
            dataset = root / f"d{seed}"
            generate("base", 20260000 + seed, dataset, no_drift=args.no_drift)
            result, _ = run_kernel(
                args.binary,
                dataset / "ledger.txt",
                dataset / "facts.csv",
                dataset / "events.csv",
            )
            truth = json.loads((dataset / "truth.json").read_text(encoding="utf-8"))
            summary = assess(result, truth, not args.no_drift)
            summary["seed"] = seed
            summaries.append(summary)

    def summarize(key: str, mode="max"):
        values = [s[key] for s in summaries if s[key] is not None]
        if not values:
            return None
        return max(values) if mode == "max" else min(values)

    out = {
        "runs": len(summaries),
        "no_drift": args.no_drift,
        "max_over_0_5pp": summarize("over_0_5pp"),
        "min_coverage": summarize("coverage", "min"),
        "max_width_ratio": summarize("width_ratio"),
        "max_merge_delta_pp": summarize("merge_delta_pp"),
        "bias_direction_recall": (
            sum(s["bias_direction_ok"] for s in summaries)
            / max(1, sum(s["bias_truth"] for s in summaries))
        ),
        "bias_fp_batch_rate": sum(s["bias_fp_batches"] for s in summaries)
        / max(1, sum(s["batch_count"] for s in summaries)),
        "drift_onset_hits": sum(1 for s in summaries if s["drift_onset_ok"]),
        "drift_fp_batch_rate": sum(s["drift_fp_batches"] for s in summaries)
        / max(1, sum(s["batch_count"] for s in summaries)),
        "min_records_per_second": summarize("rps", "min"),
        "max_rss_mib": summarize("rss_mib"),
    }
    print(json.dumps(out, indent=2))
    failed = []
    if out["max_over_0_5pp"] != 0:
        failed.append("proportion")
    if out["min_coverage"] is not None and out["min_coverage"] < 0.93:
        failed.append("coverage")
    if out["max_width_ratio"] > 1.35:
        failed.append("width")
    if out["max_merge_delta_pp"] > 1.2:
        failed.append("merge")
    if args.no_drift:
        if out["drift_fp_batch_rate"] > 0.05:
            failed.append("drift false positive")
    else:
        if out["drift_onset_hits"] < 0.90 * out["runs"]:
            failed.append("drift onset")
        if out["drift_fp_batch_rate"] > 0.05:
            failed.append("drift false positive")
    if out["bias_direction_recall"] < 0.95:
        failed.append("bias direction")
    if out["bias_fp_batch_rate"] > 0.03:
        failed.append("bias false positive")
    if out["min_records_per_second"] < 25000:
        failed.append("throughput")
    if out["max_rss_mib"] > 256:
        failed.append("memory")
    if failed:
        print("FAILED: " + ", ".join(failed), file=sys.stderr)
        return 1
    print("stress: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
