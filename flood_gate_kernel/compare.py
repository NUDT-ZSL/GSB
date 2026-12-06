"""Sort-based baseline comparison and schedule slot validation."""

from __future__ import annotations
from typing import Any


COMPARED_FIELDS = ("water_level_mean", "opening_count", "alarm_count")


def _group_key(group: dict[str, Any]) -> tuple[str, str]:
    return str(group.get("station_id", "")), str(group.get("window_id", ""))


def compare_results(baseline: dict[str, Any], shared: dict[str, Any]) -> dict[str, Any]:
    baseline_results = baseline.get("results", {})
    shared_results = shared.get("results", {})
    differences: list[dict[str, Any]] = []
    compared_queries = 0
    compared_groups = 0
    first_difference: dict[str, Any] | None = None

    query_ids = sorted(set(baseline_results) | set(shared_results))
    for query_id in query_ids:
        baseline_query = baseline_results.get(query_id) or {}
        shared_query = shared_results.get(query_id) or {}
        baseline_status = baseline_query.get("status", "trusted")
        shared_status = shared_query.get("status", "trusted")

        if baseline_status != shared_status:
            difference = {
                "query_id": query_id,
                "group_key": None,
                "field": "status",
                "baseline": baseline_status,
                "shared": shared_status,
                "reason": "query trust status differs",
            }
            differences.append(difference)
            if first_difference is None:
                first_difference = difference
            continue

        if baseline_status == "untrusted":
            continue

        baseline_groups = sorted(baseline_query.get("groups", []), key=_group_key)
        shared_groups = sorted(shared_query.get("groups", []), key=_group_key)
        baseline_map = {_group_key(group): group for group in baseline_groups}
        shared_map = {_group_key(group): group for group in shared_groups}
        keys = sorted(set(baseline_map) | set(shared_map))
        compared_queries += 1

        for key in keys:
            compared_groups += 1
            baseline_group = baseline_map.get(key)
            shared_group = shared_map.get(key)
            if baseline_group is None or shared_group is None:
                difference = {
                    "query_id": query_id,
                    "station_id": key[0],
                    "window_id": key[1],
                    "group_key": list(key),
                    "field": "group_presence",
                    "baseline": "present" if baseline_group else "missing",
                    "shared": "present" if shared_group else "missing",
                    "reason": "group set differs after sorting by station_id and window_id",
                }
                differences.append(difference)
                if first_difference is None:
                    first_difference = difference
                continue

            for field in COMPARED_FIELDS:
                baseline_value = baseline_group.get(field)
                shared_value = shared_group.get(field)
                equal = baseline_value == shared_value
                if isinstance(baseline_value, float) and isinstance(shared_value, float):
                    equal = abs(baseline_value - shared_value) <= 1e-9
                if not equal:
                    difference = {
                        "query_id": query_id,
                        "station_id": key[0],
                        "window_id": key[1],
                        "group_key": list(key),
                        "field": field,
                        "baseline": baseline_value,
                        "shared": shared_value,
                        "reason": "aggregate value differs",
                    }
                    differences.append(difference)
                    if first_difference is None:
                        first_difference = difference

    return {
        "status": "match" if not differences else "mismatch",
        "differences": differences,
        "difference_count": len(differences),
        "first_difference": first_difference,
        "compared_queries": compared_queries,
        "compared_groups": compared_groups,
        "sort_order": ["station_id", "window_id"],
        "guarantee": "Empty differences means shared routed result equals independent full-scan baseline.",
    }


def validate_schedule(
    schedule: list[dict[str, Any]],
    slots: int,
    stages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    events: list[tuple[int, int, str, str]] = []
    for entry in schedule:
        start = int(entry["start_logical_time"])
        end = int(entry["end_logical_time"])
        if end < start:
            events.append((start, 2, entry["task_id"], "invalid_interval"))
        events.append((start, 1, entry["task_id"], "start"))
        events.append((end, -1, entry["task_id"], "end"))

    active = 0
    peak = 0
    violations: list[dict[str, Any]] = []
    for moment, delta, task_id, kind in sorted(events, key=lambda event: (event[0], event[1])):
        active += delta
        peak = max(peak, active)
        if active > slots:
            violations.append(
                {"moment": moment, "active_slots": active, "task_id": task_id, "event": kind}
            )
    stage_barrier = validate_stage_barriers(schedule, stages)
    slot_valid = not violations and all(
        int(entry["end_logical_time"]) >= int(entry["start_logical_time"]) for entry in schedule
    )
    return {
        "slot_limit": slots,
        "observed_peak_slots": peak,
        "violations": violations,
        "stage_barrier": stage_barrier,
        "valid": slot_valid and stage_barrier["valid"],
    }


def validate_stage_barriers(
    schedule: list[dict[str, Any]], stages: list[dict[str, Any]] | None
) -> dict[str, Any]:
    """Check half-open intervals so a child starts no earlier than parent end."""
    starts: dict[str, int] = {}
    ends: dict[str, int] = {}
    for entry in schedule:
        stage_id = entry["stage_id"]
        start = int(entry["start_logical_time"])
        end = int(entry["end_logical_time"])
        starts[stage_id] = min(starts.get(stage_id, start), start)
        ends[stage_id] = max(ends.get(stage_id, end), end)

    violations: list[dict[str, Any]] = []
    for stage in stages or []:
        stage_id = stage["stage_id"]
        for dependency_id in stage.get("depends_on", []) or []:
            if stage_id in starts and dependency_id in ends:
                if starts[stage_id] < ends[dependency_id]:
                    violations.append(
                        {
                            "child_stage": stage_id,
                            "parent_stage": dependency_id,
                            "child_start": starts[stage_id],
                            "parent_end": ends[dependency_id],
                        }
                    )
    return {"valid": not violations, "violations": violations}
