#!/usr/bin/env python3
"""Independent verification of persisted run artifacts (stdlib only).

Reads a run directory (e.g. ``out/full``) and checks, without importing the
pipeline math:

* every candidate contribution ledger sums to its ranking score within tol;
* ``explainable`` flags agree with the measured error;
* every contribution record carries edge type / degree bucket / sample weight;
* coverage marker counts and gap accounting are internally consistent.

Usage: python3 scripts/verify_artifacts.py out/full [--tol 1e-8]
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path

REQUIRED_RECORD_KEYS = {
    "neighbor_id", "edge_id", "edge_type", "degree", "bucket",
    "bucket_index", "sample_weight", "weight_share_in_channel", "contribution",
}


def load(path: Path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def verify(run_dir: Path, tol: float) -> list[str]:
    errors: list[str] = []
    rankings = load(run_dir / "rankings.json")
    contributions = load(run_dir / "contributions.json")
    samples = load(run_dir / "neighbor_samples.json")
    coverage = load(run_dir / "coverage_report.json")
    preferences = load(run_dir / "preferences.json")

    candidate_accounts = 0
    records_checked = 0
    unexplained = 0

    for target_id, rank_entries in rankings.items():
        score_by_candidate = {entry["candidate_id"]: entry["score"] for entry in rank_entries}
        if target_id not in contributions:
            errors.append(f"{target_id}: missing contributions")
            continue
        contrib_doc = contributions[target_id]
        pref_doc = preferences.get(target_id, {})
        if bool(contrib_doc.get("preference_degraded")) != bool(pref_doc.get("degraded")):
            errors.append(f"{target_id}: degradation flag mismatch between preferences and contributions")

        for block in contrib_doc["candidates"]:
            candidate_id = block["candidate_id"]
            candidate_accounts += 1
            records = block["neighbor_contributions"]
            records_checked += len(records)
            for record in records:
                missing = REQUIRED_RECORD_KEYS - set(record)
                if missing:
                    errors.append(f"{target_id}/{candidate_id}: record {record.get('edge_id')} missing {sorted(missing)}")
                if not isinstance(record["sample_weight"], (int, float)) or record["sample_weight"] <= 0:
                    errors.append(f"{target_id}/{candidate_id}/{record.get('edge_id')}: bad sample_weight")

            recomputed_sum = math.fsum(record["contribution"] for record in records)
            score = score_by_candidate.get(candidate_id)
            if score is None:
                errors.append(f"{target_id}: candidate {candidate_id} missing from rankings")
                continue
            error = abs(recomputed_sum - score)
            bound = tol * max(1.0, abs(score))
            if error > bound:
                errors.append(
                    f"{target_id}/{candidate_id}: contribution sum {recomputed_sum!r} != score {score!r} "
                    f"(err {error:.3e} > tol {tol:.0e})"
                )
            if block["explainable"] != (error <= bound):
                errors.append(f"{target_id}/{candidate_id}: explainable flag {block['explainable']} inconsistent")
            if not block["explainable"]:
                unexplained += 1

        sample = samples[target_id]
        if sample["selected_count"] != len(sample["neighbors"]):
            errors.append(f"{target_id}: selected_count inconsistent with neighbours list")
        if sample["gap"] != sample["budget"] - sample["selected_count"]:
            errors.append(f"{target_id}: gap accounting inconsistent")

    recomputed_counts = Counter()
    for info in coverage["per_target"].values():
        for marker in info["markers"]:
            recomputed_counts[marker["code"]] += 1
    if dict(recomputed_counts) != coverage["marker_counts"]:
        errors.append(f"coverage marker_counts mismatch: {coverage['marker_counts']} vs {dict(recomputed_counts)}")

    for gap in coverage["gap_targets"]:
        info = coverage["per_target"][gap["target_id"]]
        if gap["gap"] != info["gap"] or gap["budget"] != info["budget"]:
            errors.append(f"gap target {gap['target_id']}: gap entry inconsistent with per-target report")

    print(f"verified {run_dir}: targets={len(rankings)} candidate_accounts={candidate_accounts} "
          f"contribution_records={records_checked} unexplained={unexplained}")
    print(f"marker counts: {json.dumps(coverage['marker_counts'], ensure_ascii=False, sort_keys=True)}")
    return errors


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: verify_artifacts.py <run_dir> [--tol 1e-8] [more_run_dirs...]", file=sys.stderr)
        return 3
    tol = 1e-8
    run_dirs: list[Path] = []
    index = 1
    while index < len(argv):
        if argv[index] == "--tol":
            tol = float(argv[index + 1])
            index += 2
        else:
            run_dirs.append(Path(argv[index]))
            index += 1
    all_errors: list[str] = []
    for run_dir in run_dirs:
        if not run_dir.is_dir():
            print(f"run dir not found: {run_dir}", file=sys.stderr)
            return 4
        all_errors.extend(verify(run_dir, tol))
    if all_errors:
        print(f"\nARTIFACT VERIFICATION FAILED: {len(all_errors)} problem(s)")
        for error in all_errors[:30]:
            print(f"  - {error}")
        return 1
    print("\nARTIFACT VERIFICATION OK: contribution ledgers close and coverage accounting is consistent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
