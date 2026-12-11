#!/usr/bin/env python3
"""End-to-end acceptance checks for the gauge-review kernel.

The script consumes the ledger/reference/manifest triple supplied in
artifacts/corpus and writes a machine-readable report under
artifacts/runs/acceptance.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import time
from pathlib import Path


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def run_kernel(binary: Path, ledger: Path, reference: Path, output: Path,
               config: str = "canonical", order: str = "canonical") -> dict:
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(binary), "process", str(ledger),
        "--reference", str(reference),
        "--output", str(output),
        "--config", config,
        "--group-order", order,
        "--format", "none",
    ]
    started = time.perf_counter()
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    wall = time.perf_counter() - started
    report = load_json(output)
    report["_wall_seconds"] = wall
    return report


def by_id(items):
    return {item["batch_id"]: item for item in items}


def decision_mismatches(report: dict, reference: dict) -> list:
    refs = by_id(reference["batches"])
    problems = []
    for batch in report["batches"]:
        ref = refs.get(batch["batch_id"])
        if ref is None or "decision" not in ref:
            continue
        if batch["decision"] != ref["decision"]:
            problems.append({
                "batch_id": batch["batch_id"],
                "report": batch["decision"],
                "reference": ref["decision"],
            })
    return problems


def coverage(report: dict, reference: dict) -> dict:
    refs = by_id(reference["batches"])
    used = covered = 0
    failures = []
    for batch in report["batches"]:
        ref = refs.get(batch["batch_id"])
        if ref is None or "combined_metric" not in ref:
            continue
        used += 1
        value = ref["combined_metric"]
        if batch["ci95_low"] - 1e-9 <= value <= batch["ci95_high"] + 1e-9:
            covered += 1
        else:
            failures.append(batch["batch_id"])
    return {
        "n": used,
        "covered": covered,
        "ratio": covered / used if used else 0.0,
        "failures": failures,
    }


def endpoint_stability(left: dict, right: dict) -> dict:
    lhs = by_id(left["batches"])
    rhs = by_id(right["batches"])
    worst = 0.0
    violations = []
    for batch_id, a in lhs.items():
        b = rhs.get(batch_id)
        if b is None:
            continue
        for field in ("ci95_low", "ci95_high"):
            denominator = max(abs(a[field]), abs(b[field]), 1e-12)
            relative = abs(a[field] - b[field]) / denominator
            worst = max(worst, relative)
            if relative > 0.02:
                violations.append({
                    "batch_id": batch_id,
                    "field": field,
                    "relative": relative,
                })
    return {"worst_relative": worst, "violations": violations}


def outlier_check(report: dict, manifest: dict) -> dict:
    expected = set()
    for batch in manifest["batches"]:
        for item in batch.get("expected_outliers", []):
            expected.add((
                batch["batch_id"], item["operator_id"], item["part_id"],
                str(item["replicate_id"]), round(float(item["value"]), 6),
            ))
    listed = set()
    for batch in report["batches"]:
        for item in batch.get("outliers", []):
            listed.add((
                batch["batch_id"], item["operator_id"], item["part_id"],
                str(item["replicate_id"]), round(float(item["value"]), 6),
            ))
    missing = sorted(expected - listed)
    return {
        "expected": len(expected),
        "listed": len(listed),
        "missing": len(missing),
        "missing_items": missing[:20],
    }


def boundary_check(report: dict, manifest: dict) -> dict:
    expected = set()
    for batch in manifest["batches"]:
        for item in batch.get("expected_boundaries", []):
            expected.add((batch["batch_id"], item["combination"], item["reason"]))
    listed = set()
    for item in report.get("boundary_list", []):
        listed.add((item["batch_id"], item["combination"], item["reason"]))
    missing = sorted(expected - listed)
    wrong_decision = []
    report_batches = by_id(report["batches"])
    for batch_id, _, _ in expected:
        batch = report_batches.get(batch_id)
        if batch is not None and batch["decision"] != "not_evaluated":
            wrong_decision.append(batch_id)
    return {
        "expected": len(expected),
        "listed": len(listed),
        "missing": len(missing),
        "missing_items": missing[:20],
        "wrong_decision": sorted(set(wrong_decision)),
    }


def bias_check(report: dict, reference: dict) -> dict:
    refs = by_id(reference["batches"])
    released = []
    problems = []
    detected = 0
    for batch in report["batches"]:
        ref = refs.get(batch["batch_id"], {})
        if ref.get("type") != "bias":
            continue
        detected += 1
        bias = batch.get("bias", {})
        if batch["decision"] != "retest":
            released.append(batch["batch_id"])
        if not bias.get("detected"):
            problems.append({"batch_id": batch["batch_id"], "problem": "not_detected"})
            continue
        if bias.get("operator_id") != ref.get("bias_operator"):
            problems.append({
                "batch_id": batch["batch_id"],
                "problem": "operator",
                "got": bias.get("operator_id"),
                "expected": ref.get("bias_operator"),
            })
        expected_parts = set(ref.get("affected_parts", []))
        got_parts = {item["part_id"] for item in bias.get("affected_combinations", [])}
        if not got_parts or not got_parts.issubset(expected_parts):
            problems.append({
                "batch_id": batch["batch_id"],
                "problem": "affected_parts",
                "got": sorted(got_parts),
                "expected": sorted(expected_parts),
            })
    return {
        "batches": detected,
        "released": released,
        "problems": problems,
    }


def outlier_pair_stability(report: dict, reference: dict) -> dict:
    refs = by_id(reference["batches"])
    report_batches = by_id(report["batches"])
    changes = []
    for batch_id, ref in refs.items():
        pair_id = ref.get("pair_id")
        if not pair_id or pair_id not in report_batches:
            continue
        dirty = report_batches[batch_id]["combined_metric"]
        clean = report_batches[pair_id]["combined_metric"]
        relative = abs(dirty - clean) / max(abs(clean), 1e-12)
        changes.append({
            "batch_id": batch_id,
            "dirty": dirty,
            "clean": clean,
            "relative_change": relative,
        })
    changes.sort(key=lambda item: item["relative_change"], reverse=True)
    return {
        "batches": len(changes),
        "worst_relative_change": changes[0]["relative_change"] if changes else 0.0,
        "changes": changes[:10],
    }


def determinism(report_a: dict, report_b: dict) -> dict:
    fields = (
        "repeatability_variance",
        "reproducibility_variance",
        "combined_metric",
        "ci95_low",
        "ci95_high",
        "decision",
    )
    lhs = by_id(report_a["batches"])
    rhs = by_id(report_b["batches"])
    mismatches = []
    for batch_id, a in lhs.items():
        b = rhs.get(batch_id)
        if b is None:
            mismatches.append({"batch_id": batch_id, "field": "missing"})
            continue
        for field in fields:
            if a[field] != b[field]:
                mismatches.append({"batch_id": batch_id, "field": field})
    return {"mismatches": mismatches}


def finite_json(path: Path) -> list:
    text = path.read_text(encoding="utf-8")
    tokens = []
    for token in ("NaN", "Infinity", "-Infinity", "nan", "inf"):
        if token in text:
            tokens.append(token)
    return tokens


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default="build/gauge-review")
    parser.add_argument("--root", default=".")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    root = Path(args.root).resolve()
    binary = (root / args.binary).resolve()
    corpus = root / "artifacts" / "corpus"
    run_dir = root / "artifacts" / "runs" / "acceptance"
    run_dir.mkdir(parents=True, exist_ok=True)

    profiles = {}
    for profile in ("base", "triple"):
        ledger = corpus / profile / "ledger.csv"
        reordered = corpus / profile / "ledger_reordered.csv"
        reference = corpus / profile / "reference.json"
        manifest = corpus / profile / "manifest.json"
        canonical = None
        variant = None
        wall_times = []
        for index in range(args.runs):
            report = run_kernel(
                binary, ledger, reference,
                run_dir / f"{profile}-run{index}.json",
                "canonical", "canonical")
            wall_times.append(report["_wall_seconds"])
            if canonical is None:
                canonical = report
        variant = run_kernel(
            binary, reordered if reordered.exists() else ledger, reference,
            run_dir / f"{profile}-variant.json",
            "stable-b", "reverse")
        profiles[profile] = {
            "report": canonical,
            "variant": variant,
            "manifest": load_json(manifest),
            "reference": load_json(reference),
            "wall_times": wall_times,
            "best_wall": min(wall_times),
        }

    checks = []
    metrics = {}

    for profile, item in profiles.items():
        report = item["report"]
        reference = item["reference"]
        manifest = item["manifest"]
        mismatches = decision_mismatches(report, reference)
        cov = coverage(report, reference)
        endpoints = endpoint_stability(report, item["variant"])
        outliers = outlier_check(report, manifest)
        boundaries = boundary_check(report, manifest)
        bias = bias_check(report, reference)
        pairs = outlier_pair_stability(report, reference)
        det = determinism(report, item["variant"])
        nonfinite = finite_json(run_dir / f"{profile}-run0.json")
        metrics[profile] = {
            "decision_mismatches": len(mismatches),
            "coverage": cov,
            "endpoint_stability": endpoints,
            "outliers": outliers,
            "boundaries": boundaries,
            "bias": bias,
            "outlier_pairs": pairs,
            "determinism": det,
            "nonfinite_tokens": nonfinite,
            "wall_seconds_best": item["best_wall"],
            "peak_rss_mib": report.get("timing", {}).get("peak_rss_mib", 0.0),
        }
        checks.extend([
            {
                "name": f"{profile}/reference-decision-mismatches-zero",
                "pass": len(mismatches) == 0,
                "detail": f"mismatches={len(mismatches)}",
            },
            {
                "name": f"{profile}/coverage-ge-nominal-minus-0.03",
                "pass": cov["ratio"] >= 0.92,
                "detail": f"{cov['covered']}/{cov['n']}={cov['ratio']:.4f}",
            },
            {
                "name": f"{profile}/endpoints-stable-le-2pct",
                "pass": not endpoints["violations"],
                "detail": f"worst={endpoints['worst_relative']:.6f}",
            },
            {
                "name": f"{profile}/outlier-missing-zero",
                "pass": outliers["missing"] == 0,
                "detail": f"expected={outliers['expected']} missing={outliers['missing']}",
            },
            {
                "name": f"{profile}/outlier-pair-change-le-10pct",
                "pass": pairs["worst_relative_change"] <= 0.10,
                "detail": f"worst={pairs['worst_relative_change']:.6f}",
            },
            {
                "name": f"{profile}/bias-localized-and-retest",
                "pass": not bias["released"] and not bias["problems"],
                "detail": f"released={len(bias['released'])} problems={len(bias['problems'])}",
            },
            {
                "name": f"{profile}/boundaries-complete",
                "pass": boundaries["missing"] == 0 and not boundaries["wrong_decision"],
                "detail": f"expected={boundaries['expected']} missing={boundaries['missing']}",
            },
            {
                "name": f"{profile}/deterministic-fields",
                "pass": not det["mismatches"],
                "detail": f"mismatches={len(det['mismatches'])}",
            },
            {
                "name": f"{profile}/finite-output",
                "pass": not nonfinite,
                "detail": f"tokens={nonfinite}",
            },
        ])

    base = metrics["base"]
    triple = metrics["triple"]
    time_ratio = (triple["wall_seconds_best"] /
                  max(base["wall_seconds_best"], 1e-12))
    rss_ratio = triple["peak_rss_mib"] / max(base["peak_rss_mib"], 1e-12)
    checks.extend([
        {
            "name": "300-batches-under-240s",
            "pass": base["wall_seconds_best"] <= 240.0,
            "detail": f"best_wall={base['wall_seconds_best']:.3f}s",
        },
        {
            "name": "300-batches-peak-rss-under-320mib",
            "pass": base["peak_rss_mib"] <= 320.0,
            "detail": f"peak_rss={base['peak_rss_mib']:.2f}MiB",
        },
        {
            "name": "triple-scale-time-ratio-le-2.5",
            "pass": time_ratio <= 2.5,
            "detail": f"ratio={time_ratio:.3f}",
        },
        {
            "name": "triple-scale-rss-ratio-le-2",
            "pass": rss_ratio <= 2.0,
            "detail": f"ratio={rss_ratio:.3f}",
        },
    ])

    passed = sum(1 for check in checks if check["pass"])
    report = {
        "schema": "gauge-acceptance-report/v1",
        "overall_pass": passed == len(checks),
        "check_count": len(checks),
        "passed_count": passed,
        "failed_count": len(checks) - passed,
        "metrics": metrics,
        "checks": checks,
    }
    (run_dir / "acceptance-report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    lines = [
        "GAUGE ACCEPTANCE " + ("PASS" if report["overall_pass"] else "FAIL"),
        f"checks={passed}/{len(checks)}",
        f"base coverage={base['coverage']['ratio']:.4f} "
        f"triple coverage={triple['coverage']['ratio']:.4f}",
        f"base wall={base['wall_seconds_best']:.3f}s "
        f"triple wall={triple['wall_seconds_best']:.3f}s "
        f"ratio={time_ratio:.3f}",
        f"base rss={base['peak_rss_mib']:.2f}MiB "
        f"triple rss={triple['peak_rss_mib']:.2f}MiB ratio={rss_ratio:.3f}",
    ]
    (run_dir / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if report["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
