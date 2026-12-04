"""Targeted clock-bias revision with local and full recomputation."""

from __future__ import annotations

import json
from typing import Any

from .clock import make_revised_estimate
from .pipeline import (
    analyze_dataset,
    aggregate_window_coverage,
    evaluate_decisions,
    annotate_event_window_relations,
    map_events_to_unified_time,
)
from .timewin import locate_half_open_window


COVERAGE_COMPARE_FIELDS = (
    "covered_event_count",
    "type_counts",
    "device_counts",
    "high_confidence_covered_count",
    "low_confidence_covered_count",
    "boundary_event_count",
    "interval_crossing_event_count",
    "covered_event_ids",
    "boundary_event_ids",
    "interval_crossing_event_ids",
)

VERDICT_COMPARE_FIELDS = (
    "window_id",
    "ruling",
    "trigger_event_count",
    "type_composition",
    "device_composition",
    "trigger_event_ids",
    "candidate_event_ids",
    "bias_estimate_sources",
)


def compact_coverage_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: row[key]
        for key in (
            "window_id",
            "index",
            "start_ms",
            "end_ms",
            "duration_ms",
            "covered_event_count",
            "type_counts",
            "device_counts",
            "high_confidence_covered_count",
            "low_confidence_covered_count",
            "boundary_event_count",
            "interval_crossing_event_count",
            "interval_overlap_event_count",
            "covered_event_ids",
            "boundary_event_ids",
            "interval_crossing_event_ids",
        )
    }


def _comparable_value(field: str, value: Any) -> Any:
    if field in {"covered_event_ids", "boundary_event_ids", "interval_crossing_event_ids"}:
        return sorted(value or [])
    if field in {"trigger_event_ids", "candidate_event_ids"}:
        return sorted(value or [])
    if field == "bias_estimate_sources":
        return sorted(
            value or [],
            key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True),
        )
    return value


def _coverage_difference(
    baseline_row: dict[str, Any], revised_row: dict[str, Any]
) -> dict[str, Any] | None:
    differences = {}
    for field in COVERAGE_COMPARE_FIELDS:
        baseline_value = _comparable_value(field, baseline_row.get(field))
        revised_value = _comparable_value(field, revised_row.get(field))
        if baseline_value != revised_value:
            differences[field] = {
                "baseline": baseline_row.get(field),
                "revised": revised_row.get(field),
            }
    if not differences:
        return None
    return {"window_id": baseline_row["window_id"], "differences": differences}


def _verdict_difference(
    baseline_verdict: dict[str, Any], revised_verdict: dict[str, Any]
) -> dict[str, Any] | None:
    differences = {}
    for field in VERDICT_COMPARE_FIELDS:
        baseline_value = _comparable_value(field, baseline_verdict.get(field))
        revised_value = _comparable_value(field, revised_verdict.get(field))
        if baseline_value != revised_value:
            differences[field] = {
                "baseline": baseline_verdict.get(field),
                "revised": revised_verdict.get(field),
            }
    if not differences:
        return None
    return {
        "decision_id": baseline_verdict["decision_id"],
        "differences": differences,
    }


def run_bias_revision(
    dataset: dict[str, Any],
    baseline: dict[str, Any],
    device_id: str,
    revised_bias_ms: int,
    label: str | None = None,
) -> dict[str, Any]:
    baseline_estimate = next(
        estimate for estimate in baseline["estimates"] if estimate["device_id"] == device_id
    )
    revision_label = label or dataset["params"].get("revision", {}).get(
        "label", "manual-bias-revision"
    )
    revised_estimate = make_revised_estimate(
        baseline_estimate, int(revised_bias_ms), revision_label
    )
    overrides = {device_id: revised_estimate}

    full_revised = analyze_dataset(dataset, bias_overrides=overrides)

    local_mapped_events = map_events_to_unified_time(
        baseline["normalized_events"], baseline["estimates"], overrides
    )
    annotate_event_window_relations(local_mapped_events, dataset["windows"])

    affected_window_ids: set[str] = set()
    target_event_ids: set[str] = set()
    for source_events in (baseline["mapped_events"], local_mapped_events):
        for event in source_events:
            if event["device_id"] != device_id:
                continue
            target_event_ids.add(event["event_id"])
            if event.get("coverage_window_id"):
                affected_window_ids.add(event["coverage_window_id"])
            affected_window_ids.update(event.get("boundary_window_ids", []))
            affected_window_ids.update(event.get("interval_crossing_window_ids", []))
            affected_window_ids.update(event.get("interval_overlap_window_ids", []))

    windows_by_id = {window["window_id"]: window for window in dataset["windows"]}
    affected_windows = [
        windows_by_id[window_id]
        for window_id in sorted(
            affected_window_ids, key=lambda item: windows_by_id[item]["index"]
        )
    ]

    recomputed_rows_by_id: dict[str, dict[str, Any]] = {}
    for window in affected_windows:
        recomputed_rows_by_id[window["window_id"]] = aggregate_window_coverage(
            window, local_mapped_events
        )

    local_coverage = []
    for baseline_row in baseline["coverage"]:
        window_id = baseline_row["window_id"]
        local_coverage.append(
            recomputed_rows_by_id.get(window_id, baseline_row)
        )
    local_coverage_by_id = {row["window_id"]: row for row in local_coverage}

    affected_decisions = [
        decision
        for decision in dataset["decisions"]
        if (window := locate_half_open_window(
            int(decision["decision_time_ms"]), dataset["windows"]
        ))
        and window["window_id"] in recomputed_rows_by_id
    ]
    recomputed_verdicts = evaluate_decisions(
        affected_decisions,
        dataset["windows"],
        local_coverage_by_id,
        local_mapped_events,
    )
    recomputed_verdict_by_id = {
        verdict["decision_id"]: verdict for verdict in recomputed_verdicts
    }
    baseline_verdict_by_id = {
        verdict["decision_id"]: verdict for verdict in baseline["verdicts"]
    }
    local_verdicts = [
        recomputed_verdict_by_id.get(decision["decision_id"])
        or baseline_verdict_by_id[decision["decision_id"]]
        for decision in dataset["decisions"]
    ]

    local_full_coverage_divergences = []
    for local_row, full_row in zip(local_coverage, full_revised["coverage"]):
        difference = _coverage_difference(local_row, full_row)
        if difference:
            local_full_coverage_divergences.append(difference)

    local_full_verdict_divergences = []
    for local_verdict, full_verdict in zip(local_verdicts, full_revised["verdicts"]):
        difference = _verdict_difference(local_verdict, full_verdict)
        if difference:
            local_full_verdict_divergences.append(difference)

    baseline_revised_window_differences = []
    for baseline_row, revised_row in zip(baseline["coverage"], full_revised["coverage"]):
        difference = _coverage_difference(baseline_row, revised_row)
        if difference:
            baseline_revised_window_differences.append(difference)

    first_divergent_window = (
        baseline_revised_window_differences[0]["window_id"]
        if baseline_revised_window_differences
        else None
    )
    first_difference = (
        baseline_revised_window_differences[0]["differences"]
        if baseline_revised_window_differences
        else {}
    )
    first_count_change = first_difference.get("covered_event_count", {})
    first_delta = (
        int(first_count_change.get("revised", 0))
        - int(first_count_change.get("baseline", 0))
        if first_count_change
        else 0
    )

    affected_decision_rows = []
    for decision in affected_decisions:
        decision_id = decision["decision_id"]
        baseline_verdict = baseline_verdict_by_id[decision_id]
        local_verdict = recomputed_verdict_by_id[decision_id]
        full_verdict = next(
            verdict
            for verdict in full_revised["verdicts"]
            if verdict["decision_id"] == decision_id
        )
        affected_decision_rows.append(
            {
                "decision_id": decision_id,
                "replica_group": decision["replica_group"],
                "action": decision["action"],
                "decision_time_ms": int(decision["decision_time_ms"]),
                "window_id": local_verdict["window_id"],
                "baseline_ruling": baseline_verdict["ruling"],
                "local_revised_ruling": local_verdict["ruling"],
                "full_revised_ruling": full_verdict["ruling"],
                "ruling_changed_by_revision": baseline_verdict["ruling"]
                != full_verdict["ruling"],
                "baseline_trigger_event_count": baseline_verdict["trigger_event_count"],
                "revised_trigger_event_count": full_verdict["trigger_event_count"],
                "revised_type_composition": full_verdict["type_composition"],
                "revised_device_composition": full_verdict["device_composition"],
                "revised_bias_sources": full_verdict["bias_estimate_sources"],
                "revised_rationale": full_verdict["rationale"],
            }
        )

    return {
        "revision_label": revision_label,
        "device_id": device_id,
        "baseline_bias_ms": int(baseline_estimate["point_bias_ms"]),
        "revised_bias_ms": int(revised_bias_ms),
        "revised_estimate": revised_estimate,
        "target_event_count": len(target_event_ids),
        "target_event_ids": sorted(target_event_ids),
        "recomputed_window_ids": [row["window_id"] for row in affected_windows],
        "recomputed_windows": [
            compact_coverage_row(recomputed_rows_by_id[window["window_id"]])
            for window in affected_windows
        ],
        "affected_decision_ids": [row["decision_id"] for row in affected_decision_rows],
        "affected_decisions": affected_decision_rows,
        "local_vs_full": {
            "consistent": not (
                local_full_coverage_divergences
                or local_full_verdict_divergences
            ),
            "coverage_divergences": local_full_coverage_divergences,
            "decision_divergences": local_full_verdict_divergences,
        },
        "baseline_vs_revised": {
            "divergent_window_ids": [
                item["window_id"] for item in baseline_revised_window_differences
            ],
            "first_divergent_window": first_divergent_window,
            "first_covered_count_baseline": first_count_change.get("baseline"),
            "first_covered_count_revised": first_count_change.get("revised"),
            "first_covered_count_delta": first_delta,
            "window_differences": baseline_revised_window_differences,
        },
        "full_revised_windows": [
            compact_coverage_row(row) for row in full_revised["coverage"]
        ],
        "full_revised_summary": full_revised["summary"],
    }
