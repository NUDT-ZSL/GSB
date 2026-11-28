"""Utilization, bubble, and interval metrics derived from a schedule."""

from __future__ import annotations

from typing import Any

from .scheduler import verify_schedule


def _merge_intervals(
    intervals: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        previous_start, previous_end = merged[-1]
        if start <= previous_end:
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return merged


def _complement(
    intervals: list[tuple[int, int]], total_duration: int
) -> list[tuple[int, int]]:
    complement: list[tuple[int, int]] = []
    cursor = 0
    for start, end in _merge_intervals(intervals):
        if cursor < start:
            complement.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < total_duration:
        complement.append((cursor, total_duration))
    return complement


def _interval_dicts(intervals: list[tuple[int, int]]) -> list[dict[str, int]]:
    return [
        {"start_unit": start, "end_unit": end, "units": end - start}
        for start, end in intervals
    ]


def _ratio(numerator: int | float, denominator: int | float) -> float:
    if denominator == 0:
        return 0.0
    return round(float(numerator) / float(denominator), 12)


def compute_metrics(schedule: dict[str, Any]) -> dict[str, Any]:
    """Compute stage capacity metrics from the integer timeline."""

    total_duration = schedule["total_duration_units"]
    stage_count = schedule["stage_count"]
    stage_tasks: dict[int, list[dict[str, Any]]] = {
        stage_index: [] for stage_index in range(stage_count)
    }
    all_intervals: list[tuple[int, int]] = []
    for task in schedule["tasks"]:
        interval = (task["start_unit"], task["end_unit"])
        stage_tasks[task["stage_index"]].append(task)
        all_intervals.append(interval)

    stage_metrics: list[dict[str, Any]] = []
    total_busy_units = 0
    for stage_index in range(stage_count):
        intervals = [
            (task["start_unit"], task["end_unit"]) for task in stage_tasks[stage_index]
        ]
        merged_busy = _merge_intervals(intervals)
        busy_units = sum(end - start for start, end in merged_busy)
        total_busy_units += busy_units
        idle = _complement(merged_busy, total_duration)
        idle_units = sum(end - start for start, end in idle)
        stage_metrics.append(
            {
                "stage_id": f"stage-{stage_index}",
                "stage_index": stage_index,
                "busy_units": busy_units,
                "idle_units": idle_units,
                "utilization": _ratio(busy_units, total_duration),
                "busy_intervals": _interval_dicts(merged_busy),
                "bubble_intervals": _interval_dicts(idle),
            }
        )

    simultaneous_busy = _merge_intervals(all_intervals)
    simultaneous_idle = _complement(simultaneous_busy, total_duration)
    simultaneous_idle_units = sum(
        end - start for start, end in simultaneous_idle
    )
    capacity_units = stage_count * total_duration
    bubble_units = capacity_units - total_busy_units
    checks = {
        "schedule_dependencies_ok": verify_schedule(schedule)["ok"],
        "stage_intervals_partition_timeline": all(
            stage["busy_units"] + stage["idle_units"] == total_duration
            for stage in stage_metrics
        ),
        "busy_units_match_task_durations": total_busy_units
        == sum(task["duration_units"] for task in schedule["tasks"]),
        "bubble_units_match_capacity_minus_busy": bubble_units
        == capacity_units - total_busy_units,
    }
    return {
        "plan_id": schedule["plan_id"],
        "micro_batch_count": schedule["micro_batch_count"],
        "total_duration_units": total_duration,
        "stage_count": stage_count,
        "capacity_units": capacity_units,
        "total_busy_units": total_busy_units,
        "bubble_units": bubble_units,
        "bubble_rate": _ratio(bubble_units, capacity_units),
        "pipeline_bubble_rate": _ratio(bubble_units, capacity_units),
        "all_stage_idle_units": simultaneous_idle_units,
        "all_stage_idle_rate": _ratio(simultaneous_idle_units, total_duration),
        "simultaneous_bubble_rate": _ratio(
            simultaneous_idle_units, total_duration
        ),
        "definitions": {
            "bubble_rate": (
                "bubble_units / (stage_count * total_duration_units), where "
                "bubble_units is the sum of idle stage-time units"
            ),
            "utilization": "stage busy units / total_duration_units",
            "all_stage_idle_rate": (
                "time units during which every stage is simultaneously idle / total_duration_units"
            ),
        },
        "stage_metrics": stage_metrics,
        "all_stage_idle_intervals": _interval_dicts(simultaneous_idle),
        "checks": checks,
        "ok": all(checks.values()),
    }
