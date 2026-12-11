#!/usr/bin/env python3
"""Run the review kernel on generated ledgers and check business thresholds."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def run_kernel(binary: Path, ledger: Path, facts: Path, events: Path | None,
               extra: list[str] | None = None) -> tuple[dict, str]:
    cmd = [str(binary), str(ledger), "--facts", str(facts), "--quiet"]
    if events and events.exists():
        cmd += ["--events", str(events)]
    if extra:
        cmd += extra
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"kernel failed ({proc.returncode}): {proc.stderr}")
    return json.loads(proc.stdout), proc.stderr


def group_index(result: dict) -> dict[tuple[int, int], dict]:
    out = {}
    for batch in result["batches"]:
        for group in batch["groups"]:
            out[(group["batch_id"], group["group_id"])] = group
    return out


def evaluate(dataset: Path, result: dict, truth: dict) -> dict:
    validation = result["validation"]
    groups = group_index(result)
    truth_groups = {(g["batch_id"], g["group_id"]): g for g in truth["groups"]}

    bias_truth = {key: g for key, g in truth_groups.items() if g["bias_kind"]}
    bias_found = {key: g for key, g in groups.items() if g["bias"]["detected"]}
    direction_ok = 0
    for key, tg in bias_truth.items():
        kg = bias_found.get(key)
        if kg and kg["bias"]["direction"] == tg["bias_direction"]:
            direction_ok += 1
    bias_batches = {b for b, _ in bias_truth}
    false_bias_batches = {
        b
        for b, _ in bias_found
        if b not in bias_batches
    }

    drift_onset = truth["drift"]["onset_batch"]
    drift_positive = [b["batch_id"] for b in result["batches"] if b["drift"]["detected"]]
    drift_first = min(drift_positive) if drift_positive else None
    drift_directions = {
        b["drift"]["direction"] for b in result["batches"] if b["drift"]["detected"]
    }
    drift_false_positive_batches = [b for b in drift_positive if b < drift_onset]

    clean_contamination = []
    for key, tg in truth_groups.items():
        kg = groups[key]
        clean = (
            not tg["bias_kind"]
            and tg["drift_onset"] is None
            and tg["participating_injections"] >= 3
        )
        if clean and kg["decision"] == "reinject":
            clean_contamination.append(key)

    return {
        "dataset": str(dataset),
        "rows": truth["rows"],
        "groups": len(truth_groups),
        "groups_over_0_5pp": validation["groups_over_deviation_limit"],
        "coverage_ratio": validation["coverage_ratio"],
        "mean_width_ratio": validation["mean_width_ratio"],
        "width_over_cap": validation["width_ratio_over_cap"],
        "max_merge_delta_pp": validation["max_merge_delta_pp"],
        "direction_flips": validation["direction_flips"],
        "bias_truth": len(bias_truth),
        "bias_found": len(bias_found),
        "bias_direction_ok": direction_ok,
        "bias_false_positive_batches": sorted(false_bias_batches),
        "drift_first_batch": drift_first,
        "drift_directions": sorted(drift_directions),
        "drift_false_positive_batches": drift_false_positive_batches,
        "clean_reinject_contamination": [list(k) for k in clean_contamination],
        "reinject_groups": len(result["reinject_list"]),
        "accept_groups": len(result["accept_list"]),
        "extreme_rows": len(result["explicit"]["extreme_peak_intensities"]),
        "records_per_second": result["timing"]["records_per_second"],
        "peak_rss_mib": result["timing"]["peak_rss_mib"],
        "p95_batch_ms": result["timing"].get("p95_batch_ms"),
        "max_batch_ms": result["timing"].get("max_batch_ms"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, default=Path("build2/peak_review"))
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    result, _ = run_kernel(
        args.binary,
        args.dataset / "ledger.txt",
        args.dataset / "facts.csv",
        args.dataset / "events.csv",
    )
    truth = json.loads((args.dataset / "truth.json").read_text(encoding="utf-8"))
    metrics = evaluate(args.dataset, result, truth)
    text = json.dumps(metrics, indent=2)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")

    failed = []
    if metrics["groups_over_0_5pp"] != 0:
        failed.append("proportion deviation")
    if metrics["coverage_ratio"] < 0.93:
        failed.append("interval coverage")
    if metrics["mean_width_ratio"] > 1.35:
        failed.append("interval width")
    if metrics["max_merge_delta_pp"] > 1.2:
        failed.append("merge delta")
    if metrics["bias_truth"] and metrics["bias_direction_ok"] / metrics["bias_truth"] < 0.95:
        failed.append("bias direction")
    if metrics["bias_false_positive_batches"]:
        failed.append("bias false positive")
    if metrics["drift_first_batch"] != truth["drift"]["onset_batch"]:
        failed.append("drift onset")
    if metrics["drift_false_positive_batches"]:
        failed.append("drift false positive")
    if metrics["clean_reinject_contamination"]:
        failed.append("clean group contaminated")
    if failed:
        print("FAILED: " + ", ".join(failed), file=sys.stderr)
        return 1
    print("thresholds: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
