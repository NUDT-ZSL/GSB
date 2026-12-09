"""Reproducible acceptance benchmark for the repeatability diagnostic kernel."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .kernel import diagnose_payload
from .reference import reference_diagnose
from .simulation import (
    BASELINE_DESIGN,
    LARGE_DESIGN,
    OFFSET_TYPES,
    boundary_cases,
    generate_case,
)


SCHEMES = ("operator", "part", "cross")
DESIGNS = (BASELINE_DESIGN, LARGE_DESIGN)
INJECTIONS = ("grouping", "weight", "resampling")


def _compare_fields(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "estimate": result.get("estimate"),
        "ci": result.get("ci"),
        "decision": result.get("decision"),
        "offset_type": (result.get("offset") or {}).get("type"),
        "evidence": result.get("evidence"),
        "warnings": result.get("warnings"),
    }


def _same_json(left: Any, right: Any) -> bool:
    return json.dumps(left, sort_keys=True, ensure_ascii=False) == json.dumps(
        right, sort_keys=True, ensure_ascii=False
    )


def _runtime_probe() -> dict[str, Any]:
    timings: dict[str, list[float]] = {}
    for design in DESIGNS:
        payloads = [
            generate_case(
                design,
                "cross",
                "grouping",
                repeat_index=i,
                include_baseline=True,
            )
            for i in range(20)
        ]
        for payload in payloads[:3]:
            diagnose_payload(payload)
        samples = []
        for payload in payloads:
            started = time.perf_counter()
            diagnose_payload(payload)
            samples.append(time.perf_counter() - started)
        timings[design.name] = samples
    baseline = statistics.median(timings[BASELINE_DESIGN.name])
    large = statistics.median(timings[LARGE_DESIGN.name])
    ratio = large / baseline if baseline > 0 else float("inf")
    return {
        "baseline_median_sec": baseline,
        "three_x_median_sec": large,
        "time_ratio": ratio,
        "limit_ratio": 3.5,
        "pass": ratio <= 3.5,
    }


def _memory_probe(root: Path) -> dict[str, Any]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
    readings: dict[str, list[int]] = {}
    for design_name in ("baseline", "three_x"):
        values = []
        for _ in range(2):
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "gage_diag.memprobe",
                    "--design",
                    design_name,
                    "--offset",
                    "grouping",
                ],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=True,
            )
            line = [line for line in completed.stdout.splitlines() if line.strip()][-1]
            values.append(int(json.loads(line)["max_rss_kib"]))
        readings[design_name] = values
    baseline = max(readings["baseline"])
    large = max(readings["three_x"])
    ratio = large / baseline if baseline > 0 else float("inf")
    hard_limit_kib = 384 * 1024
    return {
        "baseline_max_rss_kib": baseline,
        "three_x_max_rss_kib": large,
        "memory_ratio": ratio,
        "ratio_limit": 2.0,
        "hard_limit_kib": hard_limit_kib,
        "hard_limit_mib": 384,
        "pass": large <= hard_limit_kib and ratio <= 2.0,
    }


def _boundary_probe() -> dict[str, Any]:
    cases = boundary_cases()
    details = []
    for name, payload in cases.items():
        started = time.perf_counter()
        result = diagnose_payload(payload)
        elapsed = time.perf_counter() - started
        valid_reject = (
            result.get("status") == "rejected"
            and result.get("estimate") is None
            and result.get("ci") is None
            and bool(result.get("low_confidence"))
        )
        details.append(
            {
                "case": name,
                "elapsed_sec": elapsed,
                "status": result.get("status"),
                "decision": result.get("decision"),
                "low_confidence": result.get("low_confidence"),
                "estimate": result.get("estimate"),
                "ci": result.get("ci"),
                "warnings": result.get("warnings"),
                "pass": bool(valid_reject and elapsed < 5.0),
            }
        )
    return {
        "cases": details,
        "pass": all(item["pass"] for item in details),
    }


def _determinism_probe() -> dict[str, Any]:
    checks = []
    for scheme in ("operator", "part", "cross"):
        for offset_type in ("none", "grouping", "weight", "resampling"):
            payload = generate_case(
                BASELINE_DESIGN,
                scheme,
                offset_type,
                repeat_index=9,
                include_baseline=(offset_type != "none"),
            )
            runs = [diagnose_payload(payload) for _ in range(3)]
            stable = all(
                _same_json(_compare_fields(runs[0]), _compare_fields(run))
                for run in runs[1:]
            )
            checks.append(
                {
                    "scheme": scheme,
                    "offset_type": offset_type,
                    "stable": stable,
                }
            )

    # Same raw measurement records under all three grouping schemes, a
    # rescaled weight column, and a changed resampling convention must publish
    # the same point estimate and interval.
    base = generate_case(
        BASELINE_DESIGN, "cross", "none", repeat_index=13, include_baseline=False
    )
    invariance = []
    reference_result = diagnose_payload(
        {
            "batch_id": base["batch_id"],
            "records": base["records"],
            "config": base["config"],
        }
    )
    for scheme in ("operator", "part", "cross"):
        config = dict(base["config"])
        config["grouping_scheme"] = scheme
        result = diagnose_payload(
            {
                "batch_id": base["batch_id"],
                "records": base["records"],
                "config": config,
            }
        )
        estimate_diff = abs(result["estimate"] - reference_result["estimate"])
        ci_diff = max(
            abs(result["ci"]["low"] - reference_result["ci"]["low"]),
            abs(result["ci"]["high"] - reference_result["ci"]["high"]),
        )
        invariance.append(
            {
                "change": f"grouping_scheme={scheme}",
                "estimate_diff": estimate_diff,
                "ci_max_diff": ci_diff,
                "estimate_same": estimate_diff <= 1e-12,
                "ci_same": ci_diff <= 1e-12,
            }
        )
    scaled_records = [dict(record) for record in base["records"]]
    for record in scaled_records:
        record["weight"] = float(record["weight"]) * 1.37
    result = diagnose_payload(
        {
            "batch_id": base["batch_id"],
            "records": scaled_records,
            "config": base["config"],
        }
    )
    estimate_diff = abs(result["estimate"] - reference_result["estimate"])
    ci_diff = max(
        abs(result["ci"]["low"] - reference_result["ci"]["low"]),
        abs(result["ci"]["high"] - reference_result["ci"]["high"]),
    )
    invariance.append(
        {
            "change": "global_weight_scale=1.37",
            "estimate_diff": estimate_diff,
            "ci_max_diff": ci_diff,
            "estimate_same": estimate_diff <= 1e-12,
            "ci_same": ci_diff <= 1e-12,
        }
    )
    config = dict(base["config"])
    config["resample_scheme"] = "flat"
    result = diagnose_payload(
        {
            "batch_id": base["batch_id"],
            "records": base["records"],
            "config": config,
        }
    )
    estimate_diff = abs(result["estimate"] - reference_result["estimate"])
    ci_diff = max(
        abs(result["ci"]["low"] - reference_result["ci"]["low"]),
        abs(result["ci"]["high"] - reference_result["ci"]["high"]),
    )
    invariance.append(
        {
            "change": "resample_scheme=flat",
            "estimate_diff": estimate_diff,
            "ci_max_diff": ci_diff,
            "estimate_same": estimate_diff <= 1e-12,
            "ci_same": ci_diff <= 1e-12,
        }
    )
    return {
        "repeated_runs": checks,
        "repeated_runs_pass": all(item["stable"] for item in checks),
        "convention_invariance": invariance,
        "convention_invariance_pass": all(
            item["estimate_same"] and item["ci_same"] for item in invariance
        ),
        "pass": all(item["stable"] for item in checks)
        and all(item["estimate_same"] and item["ci_same"] for item in invariance),
    }


def _truth_leakage_probe() -> dict[str, Any]:
    payload = generate_case(
        BASELINE_DESIGN,
        "cross",
        "grouping",
        repeat_index=5,
        include_baseline=True,
    )
    with_truth = diagnose_payload(payload)
    stripped = {
        "batch_id": payload["batch_id"],
        "records": payload["records"],
        "config": payload["config"],
        "baseline": payload.get("baseline"),
    }
    without_truth = diagnose_payload(stripped)
    stable = _same_json(_compare_fields(with_truth), _compare_fields(without_truth))
    return {
        "stable_without_truth": stable,
        "reference_uses_kernel_outputs": False,
        "pass": stable,
    }


def run_benchmark(repeats: int = 400, root: Path | None = None) -> dict[str, Any]:
    root = root or Path(__file__).resolve().parent.parent
    started = time.perf_counter()
    configs: list[dict[str, Any]] = []
    all_diffs: list[float] = []
    all_main_covered: list[bool] = []
    all_ref_covered: list[bool] = []
    confusion = {
        true: {predicted: 0 for predicted in INJECTIONS}
        for true in INJECTIONS
    }
    injected_total = 0
    injected_correct = 0
    clean_false_positive = 0
    clean_total = 0
    localization_total = 0
    localization_exact = 0
    evidence_incomplete = 0
    ledger: list[dict[str, Any]] = []

    for design in DESIGNS:
        for scheme in SCHEMES:
            for offset_type in OFFSET_TYPES:
                main_covered = 0
                reference_covered = 0
                diffs = []
                n = 0
                predicted_counts: dict[str, int] = {}
                for repeat_index in range(repeats):
                    payload = generate_case(
                        design,
                        scheme,
                        offset_type,
                        repeat_index=repeat_index,
                        include_baseline=(offset_type != "none"),
                    )
                    result = diagnose_payload(payload)
                    reference = reference_diagnose(
                        payload["records"],
                        payload["config"],
                        payload["truth"],
                        payload["batch_id"],
                    )
                    n += 1
                    if result.get("status") != "ok" or result.get("estimate") is None:
                        diffs.append(float("inf"))
                    else:
                        diffs.append(
                            abs(
                                float(result["estimate"])
                                - float(reference["reference_estimate"])
                            )
                        )
                    truth_value = float(payload["truth"]["proportion"])
                    ci = result.get("ci") or {}
                    covered = bool(
                        ci
                        and ci.get("low") is not None
                        and ci["low"] <= truth_value <= ci["high"]
                    )
                    main_covered += int(covered)
                    reference_covered += int(bool(reference.get("covers_truth")))
                    predicted = (result.get("offset") or {}).get("type", "none")
                    predicted_counts[predicted] = predicted_counts.get(predicted, 0) + 1

                    if offset_type == "none":
                        clean_total += 1
                        if predicted != "none":
                            clean_false_positive += 1
                    else:
                        injected_total += 1
                        if predicted == offset_type:
                            injected_correct += 1
                        if predicted in confusion[offset_type]:
                            confusion[offset_type][predicted] += 1
                        else:
                            confusion[offset_type][predicted] = (
                                confusion[offset_type].get(predicted, 0) + 1
                            )
                        evidence = result.get("evidence") or {}
                        offset = result.get("offset") or {}
                        complete = bool(
                            evidence.get("type") == offset_type
                            and offset.get("affected_strata")
                            and offset.get("remediation")
                        )
                        if not complete:
                            evidence_incomplete += 1
                        if offset_type == "grouping":
                            localization_total += 1
                            injected_operator = payload["injection"]["operator"]
                            injected_parts = set(payload["injection"]["parts"])
                            got = {
                                (cell.get("operator"), cell.get("part"))
                                for cell in offset.get("affected_cells", [])
                            }
                            expected = {
                                (injected_operator, part) for part in injected_parts
                            }
                            if got == expected:
                                localization_exact += 1
                    ledger.append(
                        {
                            "batch_id": payload["batch_id"],
                            "design": design.name,
                            "grouping_scheme": scheme,
                            "injected_offset_type": offset_type,
                            "repeat_index": repeat_index,
                            "diagnostic_estimate": result.get("estimate"),
                            "diagnostic_ci": result.get("ci"),
                            "diagnostic_covers_truth": covered,
                            "diagnostic_offset_type": predicted,
                            "decision": result.get("decision"),
                            "reference_estimate": reference.get(
                                "reference_estimate"
                            ),
                            "reference_ci": reference.get("reference_ci"),
                            "reference_covers_truth": reference.get(
                                "covers_truth"
                            ),
                            "truth_proportion": payload["truth"]["proportion"],
                            "true_offset_type": payload["truth"]["offset_type"],
                            "estimate_abs_difference": diffs[-1],
                        }
                    )

                configs.append(
                    {
                        "design": design.name,
                        "n_observations": design.n_observations,
                        "grouping_scheme": scheme,
                        "offset_type": offset_type,
                        "repeats": n,
                        "estimate_max_abs_diff": max(diffs) if diffs else None,
                        "estimate_mean_abs_diff": (
                            sum(diffs) / len(diffs)
                            if diffs and all(value != float("inf") for value in diffs)
                            else None
                        ),
                        "estimate_over_tolerance": sum(
                            1 for value in diffs if value > 0.01
                        ),
                        "main_coverage": main_covered / n,
                        "reference_coverage": reference_covered / n,
                        "predicted_offset_counts": predicted_counts,
                    }
                )
                all_diffs.extend(diffs)
                all_main_covered.extend(
                    [True] * main_covered + [False] * (n - main_covered)
                )
                all_ref_covered.extend(
                    [True] * reference_covered + [False] * (n - reference_covered)
                )

    runtime = _runtime_probe()
    memory = _memory_probe(root)
    boundaries = _boundary_probe()
    determinism = _determinism_probe()
    leakage = _truth_leakage_probe()

    estimate_ok = (
        bool(all_diffs)
        and all(value <= 0.01 for value in all_diffs)
    )
    min_coverage = min(
        item["main_coverage"] for item in configs
    )
    coverage_ok = min_coverage >= 0.90
    classification_accuracy = (
        injected_correct / injected_total if injected_total else 0.0
    )
    confusion_rate = (
        (injected_total - injected_correct) / injected_total
        if injected_total
        else 0.0
    )
    classification_ok = classification_accuracy >= 0.90 and confusion_rate <= 0.10
    localization_rate = (
        localization_exact / localization_total if localization_total else 0.0
    )
    evidence_ok = evidence_incomplete == 0 and localization_rate >= 0.90
    repeats_ok = repeats >= 400
    overall = all(
        [
            estimate_ok,
            coverage_ok,
            classification_ok,
            runtime["pass"],
            memory["pass"],
            boundaries["pass"],
            determinism["pass"],
            evidence_ok,
            leakage["pass"],
            repeats_ok,
        ]
    )

    return {
        "success": overall,
        "benchmark_version": "1.0.0",
        "repeats_per_config": repeats,
        "repeats_meet_minimum_400": repeats_ok,
        "elapsed_sec": time.perf_counter() - started,
        "estimate_consistency": {
            "tolerance": 0.01,
            "max_abs_difference": max(all_diffs) if all_diffs else None,
            "over_tolerance_batches": sum(
                1 for value in all_diffs if value > 0.01
            ),
            "pass": estimate_ok,
        },
        "interval_coverage": {
            "minimum_config_coverage": min_coverage,
            "target": 0.90,
            "main_mean_coverage": (
                sum(all_main_covered) / len(all_main_covered)
                if all_main_covered
                else 0.0
            ),
            "reference_mean_coverage": (
                sum(all_ref_covered) / len(all_ref_covered)
                if all_ref_covered
                else 0.0
            ),
            "pass": coverage_ok,
        },
        "offset_classification": {
            "injected_total": injected_total,
            "correct": injected_correct,
            "accuracy": classification_accuracy,
            "confusion_rate": confusion_rate,
            "confusion_matrix": confusion,
            "clean_total": clean_total,
            "clean_false_positives": clean_false_positive,
            "pass": classification_ok,
        },
        "runtime": runtime,
        "memory": memory,
        "boundaries": boundaries,
        "determinism": determinism,
        "evidence_trail": {
            "injected_evidence_complete": injected_total - evidence_incomplete,
            "injected_total": injected_total,
            "grouping_localization_exact": localization_exact,
            "grouping_localization_total": localization_total,
            "localization_rate": localization_rate,
            "pass": evidence_ok,
        },
        "truth_independence": leakage,
        "configs": configs,
        "reference_ledger": ledger,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=400)
    parser.add_argument(
        "--output",
        default="artifacts/diagnostic_benchmark.json",
    )
    args = parser.parse_args(argv)
    report = run_benchmark(repeats=args.repeats)
    ledger = report.pop("reference_ledger", [])
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    ledger_path = output.with_name("reference_ledger.json")
    ledger_path.write_text(
        json.dumps(ledger, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "success": report["success"],
                "estimate_pass": report["estimate_consistency"]["pass"],
                "coverage_pass": report["interval_coverage"]["pass"],
                "classification_pass": report["offset_classification"]["pass"],
                "runtime_pass": report["runtime"]["pass"],
                "memory_pass": report["memory"]["pass"],
                "boundaries_pass": report["boundaries"]["pass"],
                "determinism_pass": report["determinism"]["pass"],
                "evidence_pass": report["evidence_trail"]["pass"],
                "elapsed_sec": report["elapsed_sec"],
                "reference_ledger": str(ledger_path),
            },
            indent=2,
        )
    )
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
