"""Acceptance checks tied to the known seeded sample."""

from __future__ import annotations

import copy
import tempfile
from pathlib import Path
from typing import Any

from .generator import DEFAULT_SEED, generate_sample
from .model import Fraction, json_dumps
from .recompute import recompute_adjustment
from .simulator import simulate
from .validation import load_validation_report


DEFAULT_SAMPLE_DIR = Path("samples") / f"known_peak_seed_{DEFAULT_SEED}"


def _check(name: str, ok: bool, detail: Any = None) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _interval_tuple(interval: Any) -> tuple[str, str, Fraction | None, Fraction | None]:
    return (interval.resource_type, interval.resource_id, interval.start_time, interval.end_time)


def run_acceptance(sample_dir: str | Path | None = None) -> dict[str, Any]:
    sample_path = Path(sample_dir) if sample_dir else DEFAULT_SAMPLE_DIR
    checks: list[dict[str, Any]] = []

    if not sample_path.exists():
        generated = generate_sample(DEFAULT_SEED, sample_path)
        checks.append(_check("generate_missing_sample", True, {"path": str(sample_path), "packages": len(generated["packages"])}))
    else:
        checks.append(_check("sample_directory_exists", True, {"path": str(sample_path)}))

    scenario, errors, warnings = load_validation_report(sample_path)
    checks.append(_check("sample_validation_no_errors", not errors, {"errors": errors, "warnings": warnings}))
    if scenario is None:
        return {"ok": False, "checks": checks, "summary": "样本校验失败，无法继续验收"}

    result = simulate(scenario)
    truth = scenario.truth or {}

    # 1. Deterministic repetition.
    second_result = simulate(scenario)
    deterministic = result.to_dict() == second_result.to_dict()
    checks.append(_check("deterministic_repeat_simulation", deterministic, {
        "package_count": len(result.packages),
        "interval_count": len(result.congestion_intervals),
    }))

    generated_a = generate_sample(DEFAULT_SEED)
    generated_b = generate_sample(DEFAULT_SEED)
    checks.append(_check("seeded_generator_repeatable", generated_a == generated_b, {"seed": DEFAULT_SEED}))

    # 2. Annotated congestion intervals.
    actual_intervals = {_interval_tuple(item) for item in result.congestion_intervals}
    expected_mismatches = []
    for expected in truth.get("expected_congestion_intervals", []):
        expected_tuple = (
            expected["resource_type"],
            expected["resource_id"],
            Fraction(expected["start"]),
            Fraction(expected["end"]),
        )
        if expected_tuple not in actual_intervals:
            expected_mismatches.append({"expected": expected, "actual": [
                {"type": t[0], "id": t[1], "start": str(t[2]), "end": str(t[3])}
                for t in sorted(actual_intervals, key=lambda x: (x[0], x[1], x[2]))
            ]})
    checks.append(_check(
        "truth_congestion_intervals_match",
        not expected_mismatches,
        {"expected_count": len(truth.get("expected_congestion_intervals", [])), "mismatches": expected_mismatches},
    ))

    known_bottleneck = truth.get("known_capacity_bottleneck", {})
    bottleneck_matches = any(
        item.resource_id == known_bottleneck.get("edge_id")
        and item.start_time == Fraction(known_bottleneck.get("expected_congestion_start", -1))
        and item.end_time == Fraction(known_bottleneck.get("expected_congestion_end_with_fault", -1))
        for item in result.congestion_intervals
    )
    checks.append(_check("known_edge_bottleneck_interval", bottleneck_matches, known_bottleneck))

    # 3. Annotated fault impact package list and decision.
    fault_truth = truth.get("known_fault", {})
    event_id = fault_truth.get("event_id")
    actual_impact_by_package = {
        impact["package_id"]: impact
        for impact in result.failure_impacts
        if impact["event_id"] == event_id
    }
    expected_ids = fault_truth.get("affected_package_ids", [])
    impact_problems = []
    for package_id in expected_ids:
        impact = actual_impact_by_package.get(package_id)
        if impact is None:
            impact_problems.append({"package_id": package_id, "problem": "missing_impact"})
        elif impact["decision"] != fault_truth.get("expected_decision"):
            impact_problems.append({"package_id": package_id, "problem": "bad_decision", "actual": impact["decision"]})
        elif impact.get("alternative_device_id") != fault_truth.get("expected_alternative_device_id"):
            impact_problems.append({"package_id": package_id, "problem": "bad_alternative", "actual": impact.get("alternative_device_id")})
    extra_impacts = sorted(set(actual_impact_by_package) - set(expected_ids))
    checks.append(_check(
        "truth_failure_impact_list",
        not impact_problems and not extra_impacts,
        {"expected": expected_ids, "actual": sorted(actual_impact_by_package), "problems": impact_problems, "extra": extra_impacts},
    ))

    completion_truth = fault_truth.get("expected_adjusted_completions", {})
    completion_problems = []
    package_by_id = {package["id"]: package for package in result.packages}
    for package_id, expected_completion in completion_truth.items():
        actual_completion = package_by_id[package_id]["completion_time"]
        if actual_completion != Fraction(expected_completion):
            completion_problems.append(
                {"package_id": package_id, "expected": expected_completion, "actual": str(actual_completion)}
            )
    checks.append(_check(
        "truth_adjusted_completion_times",
        not completion_problems,
        {"expected_count": len(completion_truth), "problems": completion_problems},
    ))

    expected_violations = set(truth.get("expected_violation_package_ids", []))
    actual_violations = {item["package_id"] for item in result.diagnostics["sla"]["violations"]}
    checks.append(_check(
        "truth_sla_violation_list",
        expected_violations == actual_violations,
        {"expected": sorted(expected_violations), "actual": sorted(actual_violations)},
    ))

    # 4. Manual length/speed baseline without fault events.
    baseline_scenario = copy.deepcopy(scenario)
    baseline_scenario.events = []
    baseline_result = simulate(baseline_scenario)
    no_fault_e_m1 = [
        interval for interval in baseline_result.congestion_intervals
        if interval.resource_type == "edge" and interval.resource_id == "E_M1"
    ]
    expected_no_fault_end = truth.get("known_capacity_bottleneck", {}).get("expected_no_fault_congestion_end")
    no_fault_interval_ok = (
        expected_no_fault_end is None
        or any(interval.start_time == Fraction(9) and interval.end_time == Fraction(expected_no_fault_end) for interval in no_fault_e_m1)
    )
    manual_problems = []
    manual_details = []
    for expected_check in truth.get("manual_no_fault_checks", []):
        package = next(item for item in baseline_result.packages if item["id"] == expected_check["package_id"])
        d1_visit = next(visit for visit in package["node_visits"] if visit["node_id"] == "D1")
        actual_arrival = d1_visit["arrival_time"]
        actual_start = d1_visit["sort_start_time"]
        actual_complete = d1_visit["sort_complete_time"]
        detail = {
            "package_id": package["id"],
            "arrival_D1": str(actual_arrival),
            "sort_start": str(actual_start),
            "sort_complete": str(actual_complete),
        }
        manual_details.append(detail)
        if actual_arrival != Fraction(expected_check["arrival_at_D1"]):
            manual_problems.append({**detail, "field": "arrival", "expected": expected_check["arrival_at_D1"]})
        if actual_start != Fraction(expected_check["sort_start"]):
            manual_problems.append({**detail, "field": "sort_start", "expected": expected_check["sort_start"]})
        if actual_complete != Fraction(expected_check["sort_complete"]):
            manual_problems.append({**detail, "field": "sort_complete", "expected": expected_check["sort_complete"]})
    checks.append(_check("manual_no_fault_timing", not manual_problems, {"details": manual_details, "problems": manual_problems}))
    checks.append(_check(
        "manual_no_fault_bottleneck_interval",
        no_fault_interval_ok,
        {"expected_end": expected_no_fault_end, "actual": [
            {"start": str(item.start_time), "end": str(item.end_time)} for item in no_fault_e_m1
        ]},
    ))

    # 5. Capacity adjustment local recomputation equals full adjusted replay.
    adjustment = {
        "kind": "edge_capacity",
        "target_id": "E_M1",
        "value": 4,
        "effective_from": 0,
    }
    recompute_report = recompute_adjustment(
        scenario,
        adjustment,
        baseline_result=result,
        verify_full=True,
    )
    consistency = recompute_report["consistency"]
    checks.append(_check(
        "capacity_adjustment_local_matches_full",
        consistency["all_package_moments_equal"]
        and consistency["unchanged_packages_preserved"]
        and not consistency["unexpected_changed_package_ids"],
        {
            "scope": recompute_report["scope"],
            "consistency": consistency,
            "diagnosis_diff": {
                "primary_edge_before": recompute_report["diagnosis_diff"]["primary_edge_before"],
                "primary_edge_after": recompute_report["diagnosis_diff"]["primary_edge_after"],
                "violations_before": recompute_report["diagnosis_diff"]["sla_before"]["violation_count"],
                "violations_after": recompute_report["diagnosis_diff"]["sla_after"]["violation_count"],
                "changed": recompute_report["diagnosis_diff"]["changed"],
            },
        },
    ))

    # 6. Device priority/queue policy adjustment also preserves kernel equality.
    priority_adjustment = {
        "kind": "device_priority",
        "target_id": "SORT_D2",
        "value": 1,
        "queue_mode": "fifo",
        "effective_from": 0,
    }
    priority_report = recompute_adjustment(scenario, priority_adjustment, baseline_result=result)
    priority_consistency = priority_report["consistency"]
    checks.append(_check(
        "device_priority_adjustment_local_matches_full",
        priority_consistency["all_package_moments_equal"]
        and priority_consistency["unchanged_packages_preserved"],
        {"scope_count": priority_report["scope"]["affected_package_count"], "consistency": priority_consistency},
    ))

    # 7. Validation reports numbered errors for bad entries.
    invalid_doc = {
        "name": "invalid",
        "nodes": [{"id": "N1"}, {"id": "N2"}],
        "edges": [
            {"id": "BAD_EDGE", "from": "N1", "to": "MISSING", "length": -1, "speed": 0, "capacity": 0},
            {"id": "OK_EDGE", "from": "N1", "to": "N2", "length": 2, "speed": 1, "capacity": 1},
        ],
        "packages": [
            {"id": "BAD_PKG", "arrival_time": 0, "origin": "N1", "destination": "N2", "priority": 2},
            {"id": "UNREACHABLE", "arrival_time": 1, "origin": "N1", "destination": "GHOST", "priority": 1},
        ],
        "events": [{"id": "BAD_EVENT", "device_id": "NO_DEVICE", "start": 2, "end": 1}],
    }
    with tempfile.TemporaryDirectory() as tmp:
        invalid_path = Path(tmp) / "invalid.json"
        invalid_path.write_text(json_dumps(invalid_doc), encoding="utf-8")
        _invalid_scenario, invalid_errors, _warnings = load_validation_report(invalid_path)
    error_codes = {error["code"] for error in invalid_errors}
    required_codes = {"MISSING_ENDPOINT", "INVALID_PARAMETER", "INVALID_CAPACITY", "MISSING_ENDPOINT", "DEVICE_NOT_FOUND", "INVALID_WINDOW"}
    checks.append(_check(
        "validation_numbered_error_list",
        required_codes.issubset(error_codes) and any(error["entry"].startswith("edges[") for error in invalid_errors),
        {"error_count": len(invalid_errors), "codes": sorted(error_codes), "errors": invalid_errors},
    ))

    ok = all(check["ok"] for check in checks)
    return {"ok": ok, "sample_dir": str(sample_path), "checks": checks}


def main() -> int:
    report = run_acceptance()
    print(json_dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
