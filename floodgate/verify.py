"""Truth-based acceptance checks for generated samples and decisions."""

from __future__ import annotations

import json
import os
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .generator import generate_scenario
from .util import (
    atomic_write_json,
    canonical_json,
    read_json_lines,
    sha256_file,
)


def _json(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected JSON object")
    return value


def _check(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {
        "name": name,
        "passed": bool(passed),
        "details": details,
    }


def _estimate_tolerance(
    truth: dict[str, Any], metric: str, source: str
) -> float:
    by_source = truth.get("estimation_tolerance_by_source", {}).get(source, {})
    if metric in by_source:
        return float(by_source[metric])
    return float(truth.get("estimation_tolerance", {}).get(metric, 1.0))


def _expected_source_ok(
    expected: str, source_counts: dict[str, int], estimated_count: int
) -> bool:
    if expected == "same_station_relation":
        return source_counts.get("same_station_relation", 0) >= max(
            1, estimated_count // 2
        )
    if expected == "neighbor_propagation":
        return source_counts.get("neighbor_propagation", 0) >= max(
            1, estimated_count // 2
        )
    if expected == "mixed_or_neighbor_propagation":
        return (
            source_counts.get("same_station_relation", 0) > 0
            or source_counts.get("neighbor_propagation", 0) > 0
            or source_counts.get("unestimated", 0) > 0
        )
    if expected == "unestimated_or_neighbor_propagation":
        return (
            source_counts.get("unestimated", 0) > 0
            or source_counts.get("neighbor_propagation", 0) > 0
        )
    return True


def verify_sample(
    *,
    sample_dir: str | Path,
    decision_dir: str | Path,
    acceptance_out: str | Path | None = None,
) -> dict[str, Any]:
    sample = Path(sample_dir)
    decision = Path(decision_dir)
    truth = _json(sample / "truth.json")
    scaling = _json(sample / "scaling.json")
    report = _json(decision / "decision_report.json")
    blindspots = _json(decision / "blind_spots.json")
    protections = _json(decision / "control_protection.json")["protections"]
    duplicate_doc = _json(decision / "duplicates.json")
    run_summary = _json(decision / "run_summary.json")
    estimates = read_json_lines(decision / "estimates.jsonl")
    duplicate_records = duplicate_doc["duplicates"]
    if not duplicate_records and not isinstance(duplicate_records, list):
        raise ValueError("duplicates.json: duplicates must be a list")

    checks: list[dict[str, Any]] = []
    truth_intervals = truth["missing_intervals"]
    report_intervals = report["missing_intervals"]
    estimates_by_key = {
        (item["station_id"], item["metric"], int(item["logical_tick"])): item
        for item in estimates
    }

    # 1. Exact blind-spot alignment against generator truth.
    matched_interval_count = 0
    interval_mismatches = []
    for expected in truth_intervals:
        candidates = [
            actual
            for actual in report_intervals
            if actual["station_id"] == expected["station_id"]
            and actual["metric"] == expected["metric"]
            and actual["start_tick"] == expected["start_tick"]
            and actual["end_tick"] == expected["end_tick"]
            and actual["endpoint"] == expected["endpoint"]
        ]
        if candidates:
            matched_interval_count += 1
        else:
            interval_mismatches.append(
                {
                    "station_id": expected["station_id"],
                    "metric": expected["metric"],
                    "expected_range": [
                        expected["start_tick"],
                        expected["end_tick"],
                    ],
                    "actual_ranges": [
                        [actual["start_tick"], actual["end_tick"]]
                        for actual in report_intervals
                        if actual["station_id"] == expected["station_id"]
                        and actual["metric"] == expected["metric"]
                    ],
                }
            )
    checks.append(
        _check(
            "blind_spot_intervals_match_truth",
            matched_interval_count == len(truth_intervals),
            expected=len(truth_intervals),
            matched=matched_interval_count,
            mismatches=interval_mismatches,
        )
    )

    # 2. Truth-based estimate source, confidence, and numeric accuracy.
    source_failures = []
    confidence_failures = []
    numeric_failures = []
    estimate_ticks_checked = 0
    interval_source_details = []
    for expected in truth_intervals:
        rows = [
            estimates_by_key[(expected["station_id"], expected["metric"], tick)]
            for tick in range(expected["start_tick"], expected["end_tick"] + 1)
            if (expected["station_id"], expected["metric"], tick) in estimates_by_key
        ]
        source_counts = dict(Counter(row["source"] for row in rows))
        estimated_rows = [row for row in rows if row.get("value") is not None]
        estimated_count = len(estimated_rows)
        expected_source = expected["expected_estimate_source"]
        source_ok = _expected_source_ok(expected_source, source_counts, estimated_count)
        interval_source_details.append(
            {
                "missing_interval_id": expected["missing_interval_id"],
                "expected_source": expected_source,
                "actual_source_counts": source_counts,
                "source_ok": source_ok,
            }
        )
        if not source_ok:
            source_failures.append(interval_source_details[-1])
        if estimated_rows:
            confidence_values = [float(row["confidence"]) for row in estimated_rows]
            if not (
                min(confidence_values) >= float(expected["expected_confidence_min"])
                and max(confidence_values) <= float(expected["expected_confidence_max"])
            ):
                confidence_failures.append(
                    {
                        "missing_interval_id": expected["missing_interval_id"],
                        "expected_range": [
                            expected["expected_confidence_min"],
                            expected["expected_confidence_max"],
                        ],
                        "actual_min": min(confidence_values),
                        "actual_max": max(confidence_values),
                    }
                )
        for row in estimated_rows:
            estimate_ticks_checked += 1
            tick = int(row["logical_tick"])
            truth_value = float(expected["truth_values"][str(tick)])
            error = abs(float(row["value"]) - truth_value)
            tolerance = _estimate_tolerance(
                truth, expected["metric"], row["source"]
            )
            if error > tolerance:
                numeric_failures.append(
                    {
                        "missing_interval_id": expected["missing_interval_id"],
                        "logical_tick": tick,
                        "metric": expected["metric"],
                        "source": row["source"],
                        "estimate": row["value"],
                        "truth": truth_value,
                        "absolute_error": round(error, 6),
                        "tolerance": tolerance,
                    }
                )
    checks.append(
        _check(
            "estimate_sources_match_truth",
            not source_failures,
            intervals=interval_source_details,
            failures=source_failures,
        )
    )
    checks.append(
        _check(
            "estimate_confidence_matches_truth",
            not confidence_failures,
            failures=confidence_failures,
        )
    )
    checks.append(
        _check(
            "estimate_values_within_truth_tolerance",
            not numeric_failures,
            estimate_ticks_checked=estimate_ticks_checked,
            failures=numeric_failures,
            tolerance_policy=truth.get("estimation_tolerance_by_source", {}),
        )
    )

    # 3. Every estimate carries provenance and a confidence label.
    provenance_failures = []
    for estimate in estimates:
        source = estimate["source"]
        if source == "same_station_relation":
            if not estimate.get("relation_id") or estimate.get("basis_station_ids") != [
                estimate["station_id"]
            ]:
                provenance_failures.append(estimate)
        elif source == "neighbor_propagation":
            if not estimate.get("basis_station_ids"):
                provenance_failures.append(estimate)
        elif source == "unestimated":
            if estimate.get("value") is not None or estimate.get("confidence") != 0:
                provenance_failures.append(estimate)
        else:
            provenance_failures.append(estimate)
        if "confidence_label" not in estimate:
            provenance_failures.append(estimate)
    checks.append(
        _check(
            "estimate_provenance_and_confidence_annotated",
            not provenance_failures,
            estimate_count=len(estimates),
            failures=provenance_failures[:10],
        )
    )

    # 4. Duplicate resolution follows the later collector clock.
    duplicate_failures = []
    for expected in truth["duplicates"]:
        matches = [
            actual
            for actual in duplicate_records
            if actual["station_id"] == expected["station_id"]
            and actual["metric"] == expected["metric"]
            and actual["logical_tick"] == expected["logical_tick"]
        ]
        if not matches:
            duplicate_failures.append(expected)
            continue
        actual = matches[0]
        if (
            actual["winner_event_id"] != expected["winner_event_id"]
            or actual["winner_value"] != expected["winner_value"]
            or expected["covered_event_id"] not in actual["covered_event_ids"]
        ):
            duplicate_failures.append(
                {"expected": expected, "actual": actual}
            )
    checks.append(
        _check(
            "duplicate_clock_resolution_matches_truth",
            not duplicate_failures,
            expected_duplicate_groups=len(truth["duplicates"]),
            failures=duplicate_failures,
        )
    )

    # 5. Relations, alerts, and report traceability.
    truth_relation_ids = {
        relation["relation_id"] for relation in truth["threshold_relations"]
    }
    report_relation_ids = {
        relation["relation_id"]
        for relation in report.get("threshold_relations", [])
        if relation.get("relation_id")
    }
    checks.append(
        _check(
            "threshold_relation_truth_present",
            truth_relation_ids == report_relation_ids and bool(truth_relation_ids),
            expected_relation_count=len(truth_relation_ids),
            report_relation_count=len(report_relation_ids),
        )
    )
    truth_relation_values = {
        relation["relation_id"]: canonical_json(relation)
        for relation in truth["threshold_relations"]
    }
    report_relation_values = {
        relation["relation_id"]: canonical_json(relation)
        for relation in report.get("threshold_relations", [])
        if relation.get("relation_id")
    }
    checks.append(
        _check(
            "threshold_relation_coefficients_match_truth",
            truth_relation_values == report_relation_values,
            mismatched_relation_ids=sorted(
                relation_id
                for relation_id in set(truth_relation_values)
                | set(report_relation_values)
                if truth_relation_values.get(relation_id)
                != report_relation_values.get(relation_id)
            ),
        )
    )
    checks.append(
        _check(
            "alerts_preserved",
            len(report["alerts"]) == len(truth["alerts"]),
            expected=len(truth["alerts"]),
            actual=len(report["alerts"]),
        )
    )

    interval_ids = {
        interval["missing_interval_id"] for interval in report_intervals
    }
    trace_failures = []
    for decision in report["decisions"]:
        if not decision["indicators"]:
            trace_failures.append(decision)
            continue
        for indicator in decision["indicators"]:
            if not indicator.get("source") or not indicator.get("confidence_label"):
                trace_failures.append(indicator)
            if indicator.get("value_is_estimate"):
                if indicator.get("missing_interval_id") not in interval_ids:
                    trace_failures.append(indicator)
    checks.append(
        _check(
            "decision_rows_are_traceable_to_station_metric_interval",
            not trace_failures,
            failure_count=len(trace_failures),
            failures=trace_failures[:5],
        )
    )

    # 6. Scaling policy constraints and capacity accounting.
    service_docs = {
        service["service_id"]: service for service in report["services"]
    }
    floor_failures = []
    step_failures = []
    cooldown_failures = []
    capacity_failures = []
    last_adjust: dict[str, int] = {}
    for decision in report["decisions"]:
        service = service_docs[decision["service_id"]]
        if (
            service["is_control_confirmation"]
            and decision["replicas_after"] < service["retention_floor"]
        ):
            floor_failures.append(decision)
        if abs(
            decision["replicas_after"] - decision["replicas_before"]
        ) > service["max_step"]:
            step_failures.append(decision)
        previous_adjust = last_adjust.get(decision["service_id"])
        if (
            previous_adjust is not None
            and decision["logical_tick"]
            < previous_adjust + service["cooldown_ticks"]
            and decision["direction"] != "hold"
        ):
            cooldown_failures.append(decision)
        if decision["direction"] != "hold":
            last_adjust[decision["service_id"]] = decision["logical_tick"]
        capacity = decision["capacity"]
        if (
            capacity["satisfied"] != (capacity["shortfall_replicas"] == 0)
            or capacity["available_replicas"] != decision["replicas_after"]
            or capacity["shortfall_replicas"]
            != max(0, capacity["required_replicas"] - decision["replicas_after"])
        ):
            capacity_failures.append(decision)
    checks.append(
        _check(
            "control_retention_floor_never_violated",
            not floor_failures,
            control_services=report["summary"]["control_services"],
            failures=floor_failures[:5],
        )
    )
    checks.append(
        _check(
            "max_scale_step_never_exceeded",
            not step_failures,
            failures=step_failures[:5],
        )
    )
    checks.append(
        _check(
            "cooling_window_never_contains_adjustment",
            not cooldown_failures,
            failures=cooldown_failures[:5],
        )
    )
    checks.append(
        _check(
            "capacity_gap_accounting_consistent",
            not capacity_failures,
            failures=capacity_failures[:5],
        )
    )
    checks.append(
        _check(
            "control_protection_list_complete",
            len(protections)
            == len(report["timeline"]["times"])
            * len(report["summary"]["control_services"]),
            expected=len(report["timeline"]["times"])
            * len(report["summary"]["control_services"]),
            actual=len(protections),
        )
    )

    # 7. Scenario-specific acceptance assertions.
    scenario = truth["scenario"]
    blindspot_endpoints = {
        endpoint["endpoint"]: endpoint for endpoint in blindspots["endpoints"]
    }
    if scenario == "steep_level_blackout":
        interval = truth_intervals[0]
        rows = [
            row
            for row in estimates
            if row["station_id"] == interval["station_id"]
            and row["metric"] == interval["metric"]
        ]
        estimated_up = any(
            decision["estimated_metric_used"]
            and decision["direction"] == "up"
            and interval["start_tick"] <= decision["logical_tick"] <= interval["end_tick"]
            for decision in report["decisions"]
        )
        checks.append(
            _check(
                "steep_level_all_missing_reconstructed_by_same_station_relation",
                rows
                and all(row["source"] == "same_station_relation" for row in rows)
                and max(float(row["confidence"]) for row in rows) >= 0.75
                and estimated_up,
                estimate_count=len(rows),
                estimated_scale_up=estimated_up,
            )
        )
    elif scenario == "adjacent_flow_reverse":
        interval = next(
            item
            for item in truth_intervals
            if item["station_id"] == "S2" and item["metric"] == "flow"
        )
        rows = [
            row
            for row in estimates
            if row["station_id"] == "S2" and row["metric"] == "flow"
        ]
        low_neighbor = any(
            row["source"] == "neighbor_propagation"
            and row["direction_conflict"]
            and float(row["confidence"]) <= 0.48
            for row in rows
        )
        low_hold = any(
            decision["low_confidence_hold"] for decision in report["decisions"]
        )
        endpoint = blindspot_endpoints["S2-FL-01"]
        checks.append(
            _check(
                "adjacent_flow_reverse_detected_and_not_trusted",
                low_neighbor
                and low_hold
                and "cooling_boundary_and_low_neighbor_confidence"
                in endpoint["priority_codes"],
                interval=interval["missing_interval_id"],
                low_confidence_examples=[
                    [row["logical_tick"], row["confidence"]]
                    for row in rows
                    if row["direction_conflict"]
                ],
            )
        )
    elif scenario == "cooling_gap":
        endpoint = blindspot_endpoints["S1-WL-01"]
        has_unestimable = endpoint["unestimated_ticks"] == 2
        has_cooling_flag = "cooling_boundary_crossed" in endpoint["priority_codes"]
        blind_spot_holds = sum(
            decision["blind_spot_hold"] for decision in report["decisions"]
        )
        cooling_suppressed = sum(
            decision["cool_down"]["blocked"] for decision in report["decisions"]
        )
        checks.append(
            _check(
                "cooling_crossing_gap_flags_unestimable_and_holds",
                has_unestimable
                and has_cooling_flag
                and blind_spot_holds >= 1
                and cooling_suppressed >= 1,
                endpoint=endpoint["endpoint"],
                unestimated_ticks=endpoint["unestimated_ticks"],
                priority_codes=endpoint["priority_codes"],
                blind_spot_hold_rows=blind_spot_holds,
                cool_down_blocked_rows=cooling_suppressed,
            )
        )

    # 8. Audit ledger uniqueness, traceability, and interrupted-resume/idempotency.
    ledger_path = Path(run_summary["ledger"]["path"])
    ledger_records = (
        read_json_lines(ledger_path) if ledger_path.exists() else []
    )
    ledger_keys = [
        (record.get("service_id"), record.get("logical_tick"))
        for record in ledger_records
    ]
    ledger_source_failures = [
        record
        for record in ledger_records
        if any(
            indicator.get("value_is_estimate")
            and not indicator.get("missing_interval_id")
            for indicator in record.get("indicators", [])
        )
    ]
    checks.append(
        _check(
            "ledger_has_one_entry_per_service_tick",
            len(ledger_records) == len(set(ledger_keys))
            == len(report["decisions"]),
            records=len(ledger_records),
            unique_keys=len(set(ledger_keys)),
            decision_rows=len(report["decisions"]),
        )
    )
    checks.append(
        _check(
            "ledger_records_estimated_source_and_interval",
            not ledger_source_failures,
            failures=ledger_source_failures[:5],
        )
    )

    # 9. Regeneration is byte-identical for the same seed.
    with tempfile.TemporaryDirectory(prefix="floodgate-regen-") as temporary:
        regen_dir = Path(temporary)
        deterministic = False
        pretty_match = None
        for pretty in (True, False):
            candidate = regen_dir / ("pretty" if pretty else "compact")
            generate_scenario(
                scenario,
                int(truth["seed"]),
                str(candidate),
                pretty=pretty,
            )
            event_match = sha256_file(candidate / "events.jsonl") == sha256_file(
                sample / "events.jsonl"
            )
            truth_match = sha256_file(candidate / "truth.json") == sha256_file(
                sample / "truth.json"
            )
            scaling_match = sha256_file(candidate / "scaling.json") == sha256_file(
                sample / "scaling.json"
            )
            if event_match and truth_match and scaling_match:
                deterministic = True
                pretty_match = pretty
                break
        checks.append(
            _check(
                "same_seed_regeneration_is_byte_identical",
                deterministic,
                pretty_json=pretty_match,
                events_sha256=sha256_file(sample / "events.jsonl"),
            )
        )

    # 10. Re-running the same input into the same ledger adds no duplicates and
    # produces a byte-identical decision report. A truncated ledger is also
    # exercised to prove that a rerun resumes from existing entries.
    with tempfile.TemporaryDirectory(prefix="floodgate-ledger-") as temporary:
        temp = Path(temporary)
        from .runner import adjudicate_files

        first = adjudicate_files(
            events_path=sample / "events.jsonl",
            scaling_path=sample / "scaling.json",
            ledger_path=temp / "ledger.jsonl",
            out_dir=temp / "first",
        )
        second = adjudicate_files(
            events_path=sample / "events.jsonl",
            scaling_path=sample / "scaling.json",
            ledger_path=temp / "ledger.jsonl",
            out_dir=temp / "second",
        )
        report_hash_equal = sha256_file(
            temp / "first" / "decision_report.json"
        ) == sha256_file(temp / "second" / "decision_report.json")
        idempotent = (
            second["ledger_summary"]["appended_entries"] == 0
            and second["ledger_summary"]["duplicate_service_tick_keys"] == 0
            and report_hash_equal
        )
        checks.append(
            _check(
                "same_input_rerun_is_ledger_idempotent_and_report_deterministic",
                idempotent,
                second_appended=second["ledger_summary"]["appended_entries"],
                duplicate_keys=second["ledger_summary"][
                    "duplicate_service_tick_keys"
                ],
                report_sha256_equal=report_hash_equal,
            )
        )

        if ledger_records:
            partial = temp / "partial-ledger.jsonl"
            cut = max(1, len(ledger_records) // 3)
            partial.write_text(
                "".join(canonical_json(record) + "\n" for record in ledger_records[:cut]),
                encoding="utf-8",
            )
            resumed = adjudicate_files(
                events_path=sample / "events.jsonl",
                scaling_path=sample / "scaling.json",
                ledger_path=partial,
                out_dir=temp / "resumed",
            )
            checks.append(
                _check(
                    "interrupted_ledger_resumes_without_duplicates",
                    resumed["ledger_summary"]["appended_entries"]
                    == len(ledger_records) - cut
                    and resumed["ledger_summary"]["duplicate_service_tick_keys"] == 0
                    and resumed["ledger_summary"]["total_entries_for_run"]
                    == len(ledger_records),
                    seeded_entries=cut,
                    appended=resumed["ledger_summary"]["appended_entries"],
                    total=resumed["ledger_summary"]["total_entries_for_run"],
                )
            )

    passed = all(check["passed"] for check in checks)
    result = {
        "schema_version": 1,
        "passed": passed,
        "sample_dir": str(sample),
        "decision_dir": str(decision),
        "scenario": scenario,
        "seed": truth["seed"],
        "checks": checks,
        "failed_check_names": [
            check["name"] for check in checks if not check["passed"]
        ],
    }
    if acceptance_out:
        atomic_write_json(acceptance_out, result)
    return result

