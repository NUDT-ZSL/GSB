#!/usr/bin/env python3
"""Independent full-reference calculator.

Reads the generator's truth.jsonl and frame.jsonl and recomputes the reference
density without importing or invoking the C++ kernel.  The acceptance verifier
also compares the result with reference.json, so a generator mistake cannot
silently become the reference.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict


def read_jsonl(path):
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frame", required=True)
    parser.add_argument("--truth", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    frame = {row["trench_id"]: row for row in read_jsonl(args.frame)}
    totals = defaultdict(float)
    total_area = 0.0
    missing_truth = []
    for row in read_jsonl(args.truth):
        trench_id = row["trench_id"]
        if trench_id not in frame:
            missing_truth.append(trench_id)
            continue
        total_area += frame[trench_id]["area_m2"]
        for category, count in row["counts"].items():
            totals[category] += float(count)
    density = {category: totals[category] / total_area for category in sorted(totals)}

    with open(args.reference, "r", encoding="utf-8") as handle:
        supplied = json.load(handle)
    supplied_density = supplied.get("density", {})
    differences = {}
    for category, value in density.items():
        reference_value = supplied_density.get(category)
        if reference_value is None or reference_value == 0:
            differences[category] = None
        else:
            differences[category] = abs(value - reference_value) / abs(reference_value)

    report = {
        "schema": "archaeodensity/oracle/v1",
        "trenches": len(frame),
        "total_area_m2": total_area,
        "count": dict(sorted(totals.items())),
        "density": density,
        "truth_ids_missing_from_frame": missing_truth,
        "reference_relative_difference": differences,
        "reference_matches": all(value is not None and value <= 1e-12
                                 for value in differences.values()) and not missing_truth,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps({"oracle": report["reference_matches"], "out": args.out}))
    if not report["reference_matches"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
