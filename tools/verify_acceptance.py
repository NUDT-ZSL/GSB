#!/usr/bin/env python3
"""End-to-end acceptance verifier for the archaeological density kernel."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
from collections import defaultdict


def load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path):
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


class Checks:
    def __init__(self):
        self.items = []

    def add(self, name, passed, detail):
        self.items.append({"name": name, "passed": bool(passed), "detail": detail})
        return passed

    @property
    def passed(self):
        return all(item["passed"] for item in self.items)


def check_bias(checks, label, summary, reference, limit=0.02):
    metrics = {}
    ok = True
    for category, reference_value in reference["density"].items():
        estimate = summary["categories"][category]["density"]
        relative = abs(estimate - reference_value) / reference_value if reference_value else math.inf
        metrics[category] = relative
        ok = ok and relative <= limit
    checks.add(f"{label}: per-category relative bias <= 2%", ok, metrics)
    return metrics


def check_combo_bias(checks, summary, reference, limit=0.02):
    combos = summary.get("grouped_comparison", [])
    ok_count = len(combos) >= 6
    worst = 0.0
    missing_fields = []
    for combo in combos:
        for category, reference_value in reference["density"].items():
            entry = combo.get("categories", {}).get(category)
            if entry is None or "density" not in entry:
                missing_fields.append(f"{combo.get('combination_id')}:{category}")
                continue
            relative = abs(entry["density"] - reference_value) / reference_value
            worst = max(worst, relative)
    ok = ok_count and not missing_fields and worst <= limit
    checks.add(
        "all layer/area combinations: complete categories and bias <= 2%",
        ok,
        {"combinations": len(combos), "worst_relative_bias": worst,
         "missing_fields": missing_fields},
    )


def check_coverage(checks, coverage):
    categories = coverage["categories"]
    coverage_ok = all(0.92 <= item["coverage"] <= 0.98 for item in categories.values())
    adjacent_ok = all(item["adjacent_max_pp"] <= 4.0 + 1e-9 for item in categories.values())
    width_ok = all(item["width_ratio_to_min_median"] <= 1.5 for item in categories.values())
    checks.add(
        "200-experiment coverage in [92%, 98%]",
        coverage_ok,
        {name: item["coverage"] for name, item in categories.items()},
    )
    checks.add(
        "adjacent coverage-count fluctuation <= 4 percentage points",
        adjacent_ok,
        {name: item["adjacent_max_pp"] for name, item in categories.items()},
    )
    checks.add(
        "interval width ratio <= 1.5x minimum median width",
        width_ok,
        {name: item["width_ratio_to_min_median"] for name, item in categories.items()},
    )


def check_detection(checks, details_path, injection):
    flagged = set()
    detail_count = 0
    complete = 0
    partial = 0
    missing = 0
    min_area_seen = math.inf
    for row in read_jsonl(details_path):
        detail_count += 1
        if row["selection_effect"]:
            flagged.add(row["trench_id"])
        if row["completeness"] == "complete":
            complete += 1
        elif row["completeness"] == "partial":
            partial += 1
        else:
            missing += 1
        min_area_seen = min(min_area_seen, row["area_m2"])
    injected = set(injection["injected_ids"])
    hit = len(flagged & injected) / len(injected) if injected else 0.0
    false_positives = len(flagged - injected)
    checks.add(
        "missing-selection localization hit rate >= 90%",
        hit >= 0.90,
        {"hit_rate": hit, "injected": len(injected), "flagged": len(flagged)},
    )
    checks.add(
        "false positives on non-injected trenches <= 3",
        false_positives <= 3,
        {"false_positives": false_positives,
         "examples": sorted(flagged - injected)[:10]},
    )
    checks.add(
        "no estimation-set narrowing (small, partial and missing records retained)",
        complete > 0 and partial > 0 and missing > 0 and min_area_seen < 6.0,
        {"complete": complete, "partial": partial, "missing": missing,
         "minimum_area_m2": min_area_seen, "detail_rows": detail_count},
    )
    return flagged


def check_attribution(checks, summary, injection):
    expected = injection.get("expected_attribution", {})
    actual = {name: item["attribution"] for name, item in summary["categories"].items()}
    ok = all(actual.get(name) == label for name, label in expected.items())
    checks.add(
        "per-category attribution distinguishes true distribution vs missing selection",
        ok,
        {"expected": expected, "actual": actual},
    )
    shares = {
        name: item["bias_contribution_share"]
        for name, item in summary["categories"].items()
    }
    finite = all(math.isfinite(value) and 0.0 <= value <= 1.0 for value in shares.values())
    total = sum(shares.values())
    checks.add(
        "category bias-contribution shares are complete and sum to 1",
        finite and abs(total - 1.0) <= 1e-9,
        {"shares": shares, "sum": total},
    )


def check_detail_weights(checks, summary, details_path, frame_ids):
    sums = defaultdict(float)
    seen = set()
    included_all = True
    positive_weight = True
    for row in read_jsonl(details_path):
        seen.add(row["trench_id"])
        included_all = included_all and bool(row["included"])
        weight = row["sample_weight"]
        positive_weight = positive_weight and math.isfinite(weight) and weight > 0
        for category, value in row["effective_counts"].items():
            sums[category] += value * weight
    max_relative = 0.0
    for category, expected in summary["categories"].items():
        actual = sums[category]
        denominator = max(abs(expected["count_estimate"]), 1.0)
        max_relative = max(max_relative, abs(actual - expected["count_estimate"]) / denominator)
    checks.add(
        "per-trench weights and effective counts reconcile with summary",
        max_relative <= 1e-6 and included_all and positive_weight,
        {"max_relative_difference": max_relative,
         "rows": len(seen), "frame_rows": len(frame_ids),
         "all_included": included_all, "weights_positive": positive_weight},
    )
    checks.add(
        "every frame trench appears exactly once in per-trench detail",
        seen == frame_ids and len(seen) == len(frame_ids),
        {"seen": len(seen), "frame": len(frame_ids),
         "missing_examples": sorted(frame_ids - seen)[:10]},
    )


def check_supplementary(checks, summary, supplementary, flagged):
    targets = {item["trench_id"] for item in supplementary.get("targets", [])}
    ok = len(targets) > 0 and targets.issubset(flagged)
    ok = ok and summary["missing"]["flagged_trenches"] == len(flagged)
    checks.add(
        "supplementary excavation list is consistent with missing diagnosis",
        ok,
        {"targets": len(targets), "flagged": len(flagged),
         "flagged_summary": summary["missing"]["flagged_trenches"]},
    )


def check_determinism(checks, run_dir, repeat_dir):
    s1 = load_json(os.path.join(run_dir, "summary.json"))
    s2 = load_json(os.path.join(repeat_dir, "summary.json"))
    density_equal = all(
        s1["categories"][name]["density"] == s2["categories"][name]["density"]
        for name in s1["categories"]
    )
    attribution_equal = all(
        s1["categories"][name]["attribution"] == s2["categories"][name]["attribution"]
        for name in s1["categories"]
    )
    groups_equal = load_json(os.path.join(run_dir, "groups.json")) == load_json(
        os.path.join(repeat_dir, "groups.json"))
    supplementary_equal = load_json(os.path.join(run_dir, "supplementary.json")) == load_json(
        os.path.join(repeat_dir, "supplementary.json"))
    with open(os.path.join(run_dir, "details.jsonl"), "rb") as a, open(
            os.path.join(repeat_dir, "details.jsonl"), "rb") as b:
        details_equal = a.read() == b.read()
    stability_ok = True
    groups1 = load_json(os.path.join(run_dir, "groups.json"))["combinations"]
    groups2 = load_json(os.path.join(repeat_dir, "groups.json"))["combinations"]
    for c1, c2 in zip(groups1, groups2):
        for category in c1["categories"]:
            d1 = c1["categories"][category]["density"]
            d2 = c2["categories"][category]["density"]
            if d1 == 0:
                continue
            if abs(d1 - d2) / abs(d1) > 0.005:
                stability_ok = False
    checks.add(
        "identical input and fixed integer parameters are field-identical",
        density_equal and attribution_equal and groups_equal and supplementary_equal and details_equal,
        {"density": density_equal, "attribution": attribution_equal,
         "groups": groups_equal, "supplementary": supplementary_equal,
         "details": details_equal},
    )
    checks.add(
        "all combinations satisfy adjacent repeat stability <= 0.5%",
        stability_ok,
        {"combinations": len(groups1)},
    )


def check_performance(checks, summary, max_rss_mib=512.0, max_elapsed_ms=180000.0):
    perf = summary["performance"]
    checks.add(
        "single-round throughput >= 50,000 trench records/s",
        perf["core_records_per_second"] >= 50000.0,
        {"core_records_per_second": perf["core_records_per_second"],
         "end_to_end_records_per_second": perf["end_to_end_records_per_second"]},
    )
    checks.add(
        "p95 batch time <= 300 ms",
        perf["p95_batch_ms"] <= 300.0,
        {"p95_batch_ms": perf["p95_batch_ms"], "batches": perf["batches"]},
    )
    checks.add(
        "peak RSS <= 512 MiB",
        perf["peak_rss_mib"] <= max_rss_mib,
        {"peak_rss_mib": perf["peak_rss_mib"]},
    )
    checks.add(
        "full round <= 180 s",
        perf["end_to_end_ms"] <= max_elapsed_ms,
        {"end_to_end_ms": perf["end_to_end_ms"]},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--repeat", required=True)
    parser.add_argument("--coverage", required=True)
    parser.add_argument("--small-data", required=True)
    parser.add_argument("--small-run", required=True)
    parser.add_argument("--oracle", required=True)
    parser.add_argument("--small-oracle", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    checks = Checks()
    reference = load_json(os.path.join(args.data, "reference.json"))
    summary = load_json(os.path.join(args.run, "summary.json"))
    frame_ids = {row["trench_id"] for row in read_jsonl(os.path.join(args.data, "frame.jsonl"))}
    injection = load_json(os.path.join(args.data, "injection.json"))

    oracle = load_json(args.oracle)
    small_oracle = load_json(args.small_oracle)
    checks.add(
        "independent oracle reproduces full and 40k references",
        oracle["reference_matches"] and small_oracle["reference_matches"],
        {"full": oracle["reference_relative_difference"],
         "small": small_oracle["reference_relative_difference"]},
    )

    check_bias(checks, "120k full run", summary, reference)
    check_combo_bias(checks, summary, reference)
    check_coverage(checks, load_json(args.coverage))

    details_path = os.path.join(args.run, "details.jsonl")
    flagged = check_detection(checks, details_path, injection)
    check_attribution(checks, summary, injection)
    check_detail_weights(checks, summary, details_path, frame_ids)
    check_supplementary(checks, summary, load_json(os.path.join(args.run, "supplementary.json")),
                        flagged)
    check_determinism(checks, args.run, args.repeat)
    check_performance(checks, summary)

    small_reference = load_json(os.path.join(args.small_data, "reference.json"))
    small_summary = load_json(os.path.join(args.small_run, "summary.json"))
    check_bias(checks, "40k scale run", small_summary, small_reference)
    check_performance(checks, small_summary)

    report = {
        "schema": "archaeodensity/acceptance/v1",
        "passed": checks.passed,
        "checks": checks.items,
        "main_summary": {
            "records": summary["input"]["records"],
            "categories": {
                name: {
                    "density": item["density"],
                    "relative_bias_vs_reference": item.get("relative_bias_vs_reference"),
                    "ci_low": item["ci_low"],
                    "ci_high": item["ci_high"],
                    "attribution": item["attribution"],
                    "bias_contribution_share": item["bias_contribution_share"],
                }
                for name, item in summary["categories"].items()
            },
            "performance": summary["performance"],
        },
        "coverage": load_json(args.coverage)["categories"],
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps({"passed": report["passed"],
                      "failed": [item["name"] for item in checks.items if not item["passed"]],
                      "out": args.out}, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
