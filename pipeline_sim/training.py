"""Training-round timing and throughput accounting."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _ratio(numerator: int | float, denominator: int | float) -> float:
    if denominator == 0:
        return 0.0
    return round(float(numerator) / float(denominator), 12)


def _relative_schedule_signature(schedule: dict[str, Any]) -> str:
    payload = [
        [
            task["task_id"],
            task["start_unit"],
            task["end_unit"],
            task["duration_units"],
        ]
        for task in schedule["tasks"]
    ]
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def _base_stage_busy_intervals(
    schedule: dict[str, Any],
) -> list[list[tuple[int, int]]]:
    by_stage: list[list[tuple[int, int]]] = [
        [] for _ in range(schedule["stage_count"])
    ]
    for task in schedule["tasks"]:
        by_stage[task["stage_index"]].append((task["start_unit"], task["end_unit"]))
    return [_merge_intervals(intervals) for intervals in by_stage]


def account_training(
    project: dict[str, Any],
    schedule: dict[str, Any],
) -> dict[str, Any]:
    """Accumulate rounds, synchronization overhead, and samples per second."""

    train_rounds = project["train_rounds"]
    sync_overhead_units = project["sync_overhead_units"]
    seconds_per_time_unit = project["seconds_per_time_unit"]
    single_round_pipeline_units = schedule["total_duration_units"]
    signature = _relative_schedule_signature(schedule)
    base_stage_intervals = _base_stage_busy_intervals(schedule)
    first_task_start = min((task["start_unit"] for task in schedule["tasks"]), default=0)
    last_task_end = max((task["end_unit"] for task in schedule["tasks"]), default=0)

    batches_by_round: dict[int, list[dict[str, Any]]] = {
        round_index: [] for round_index in range(train_rounds)
    }
    for batch in project["sample_batches"]:
        batches_by_round[batch["round_index"]].append(batch)

    rounds: list[dict[str, Any]] = []
    cumulative_units = 0
    total_samples = 0
    for round_index in range(train_rounds):
        batches = sorted(batches_by_round[round_index], key=lambda batch: batch["id"])
        samples = sum(batch["samples"] for batch in batches)
        total_samples += samples
        pipeline_start = cumulative_units
        pipeline_end = pipeline_start + single_round_pipeline_units
        sync_start = pipeline_end
        sync_end = sync_start + sync_overhead_units
        round_total_units = single_round_pipeline_units + sync_overhead_units
        round_seconds = round_total_units * seconds_per_time_unit
        cumulative_stage_intervals = [
            {
                "stage_id": f"stage-{stage_index}",
                "busy_intervals": [
                    {
                        "start_unit": pipeline_start + start,
                        "end_unit": pipeline_start + end,
                    }
                    for start, end in intervals
                ],
            }
            for stage_index, intervals in enumerate(base_stage_intervals)
        ]
        rounds.append(
            {
                "round_index": round_index,
                "batch_ids": [batch["id"] for batch in batches],
                "batch_count": len(batches),
                "samples": samples,
                "pipeline_start_unit": pipeline_start,
                "pipeline_end_unit": pipeline_end,
                "pipeline_duration_units": single_round_pipeline_units,
                "sync_start_unit": sync_start,
                "sync_end_unit": sync_end,
                "sync_overhead_units": sync_overhead_units,
                "round_total_units": round_total_units,
                "round_total_seconds": round(round_seconds, 12),
                "throughput_samples_per_second": _ratio(samples, round_seconds),
                "cumulative_end_unit": sync_end,
                "relative_schedule_signature": signature,
                "first_task_start_unit": pipeline_start + first_task_start,
                "last_task_end_unit": pipeline_start + last_task_end,
                "cumulative_stage_busy_intervals": cumulative_stage_intervals,
            }
        )
        cumulative_units = sync_end

    total_time_units = cumulative_units
    total_time_seconds = total_time_units * seconds_per_time_unit
    total_pipeline_time_units = train_rounds * single_round_pipeline_units
    checks = {
        "round_pipeline_durations_match_single_round": all(
            item["pipeline_duration_units"] == single_round_pipeline_units
            for item in rounds
        ),
        "round_relative_schedules_match": all(
            item["relative_schedule_signature"] == signature for item in rounds
        ),
        "cumulative_offsets_are_contiguous": all(
            item["pipeline_start_unit"] == (rounds[index - 1]["cumulative_end_unit"] if index else 0)
            for index, item in enumerate(rounds)
        ),
        "round_samples_match_batches": all(
            item["samples"]
            == sum(
                batch["samples"]
                for batch in project["sample_batches"]
                if batch["round_index"] == item["round_index"]
            )
            for item in rounds
        ),
        "total_units_match_round_sum": total_time_units
        == sum(item["round_total_units"] for item in rounds),
        "round_task_window_matches_pipeline": all(
            item["first_task_start_unit"] == item["pipeline_start_unit"]
            and item["last_task_end_unit"] == item["pipeline_end_unit"]
            for item in rounds
        ),
        "round_busy_intervals_are_single_round_offsets": all(
            all(
                interval["end_unit"] - interval["start_unit"]
                == base_stage_intervals[stage_index][interval_index][1]
                - base_stage_intervals[stage_index][interval_index][0]
                and interval["start_unit"]
                == item["pipeline_start_unit"]
                + base_stage_intervals[stage_index][interval_index][0]
                for stage_index, stage_item in enumerate(
                    item["cumulative_stage_busy_intervals"]
                )
                for interval_index, interval in enumerate(
                    stage_item["busy_intervals"]
                )
            )
            for item in rounds
        ),
    }
    return {
        "train_rounds": train_rounds,
        "sync_overhead_units": sync_overhead_units,
        "seconds_per_time_unit": seconds_per_time_unit,
        "single_round_pipeline_units": single_round_pipeline_units,
        "relative_schedule_signature": signature,
        "total_rounds_pipeline_units": total_pipeline_time_units,
        "rounds": rounds,
        "total_samples": total_samples,
        "total_time_units": total_time_units,
        "total_time_seconds": round(total_time_seconds, 12),
        "throughput_samples_per_second": _ratio(total_samples, total_time_seconds),
        "pipeline_only_throughput_samples_per_second": _ratio(
            total_samples, total_pipeline_time_units * seconds_per_time_unit
        ),
        "checks": checks,
        "ok": all(checks.values()),
    }
