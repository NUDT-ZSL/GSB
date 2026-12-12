"""Deterministic demo/acceptance input generator."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any

from .report import write_json, write_jsonl
from .schema import (
    EVENT_BEAM_CHANGE,
    EVENT_MAINTENANCE_COMPLETE,
    EVENT_MACHINE_STOP,
    EVENT_TASK_COMPLETE,
    EVENT_TASK_ISSUE,
    EVENT_WARP_BREAK,
    EVENT_WEFT_BREAK,
)


VARIANTS = ("V00", "V01", "V02", "V03", "V04", "V05", "V06", "V07")


def _event(
    event_id: str,
    at: int,
    source: str,
    event_type: str,
    loom_id: str,
    variety: str,
    *,
    axis_id: str = "",
    position: str = "",
    task_id: str = "",
    fault_id: str = "",
    related_id: str = "",
) -> dict[str, Any]:
    return {
        "logical_time": int(at),
        "event_id": event_id,
        "source_id": source,
        "event_type": event_type,
        "loom_id": loom_id,
        "variety": variety,
        "axis_id": axis_id,
        "position": position,
        "task_id": task_id,
        "fault_id": fault_id,
        "related_id": related_id,
    }


def generate_dataset(
    output_dir: str | Path,
    *,
    looms: int = 450,
    stops: int = 5_200,
    events_target: int = 320_000,
    seed: int = 20261212,
    pending_stops: int = 0,
    chunk_files: int = 1,
) -> dict[str, Any]:
    if looms < 400:
        raise ValueError("the acceptance workload requires at least 400 looms")
    if stops < 5_000:
        raise ValueError("the acceptance workload requires at least 5000 stops")
    if events_target < 300_000:
        raise ValueError("the acceptance workload requires at least 300000 events")

    rng = random.Random(seed)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    loom_rows: list[dict[str, Any]] = []
    loom_axes: dict[str, list[str]] = {}
    loom_variety: dict[str, str] = {}
    for index in range(looms):
        loom_id = f"L{index + 1:04d}"
        variety = VARIANTS[index % len(VARIANTS)]
        axes = [f"AX-{index + 1:04d}-{slot}" for slot in range(1, 7)]
        loom_axes[loom_id] = axes
        loom_variety[loom_id] = variety
        loom_rows.append(
            {
                "loom_id": loom_id,
                "variety": variety,
                "axes": [
                    {"axis_id": axis, "position": str(pos)}
                    for pos, axis in enumerate(axes, 1)
                ],
                "workshop": "weaving-a",
            }
        )

    subscriptions = [
        {
            "subscriber_id": "ATT-01",
            "subscription_id": "SUB-ATT-A",
            "terminal_type": "attendant",
            "loom_min": 1,
            "loom_max": 250,
            "categories": ["task", "fault"],
            "varieties": ["V00", "V01", "V02"],
        },
        {
            "subscriber_id": "ATT-02",
            "subscription_id": "SUB-ATT-B",
            "terminal_type": "attendant",
            "loom_min": 251,
            "loom_max": 450,
            "categories": ["task", "fault"],
            "varieties": ["*"],
        },
        {
            "subscriber_id": "MNT-01",
            "subscription_id": "SUB-MNT-A",
            "terminal_type": "maintenance",
            "loom_min": 1,
            "loom_max": 450,
            "categories": ["fault"],
            "varieties": ["*"],
        },
        {
            "subscriber_id": "MNT-02",
            "subscription_id": "SUB-MNT-B",
            "terminal_type": "maintenance",
            "loom_min": 120,
            "loom_max": 360,
            "event_types": ["warp_break", "weft_break", "machine_stop"],
            "varieties": ["V02", "V03", "V04", "V05"],
        },
        {
            "subscriber_id": "QC-01",
            "subscription_id": "SUB-QC-A",
            "terminal_type": "quality",
            "loom_min": 1,
            "loom_max": 450,
            "categories": ["task", "fault"],
            "varieties": ["V06", "V07"],
        },
        {
            "subscriber_id": "QC-02",
            "subscription_id": "SUB-QC-B",
            "terminal_type": "quality",
            "loom_min": 301,
            "loom_max": 450,
            "categories": ["task"],
            "varieties": ["*"],
        },
    ]

    fault_events_per_stop = 4.2
    task_budget = max(
        20,
        math.ceil((events_target - stops * fault_events_per_stop) / stops),
    )
    events: list[dict[str, Any]] = []
    truth_stops: list[dict[str, Any]] = []
    event_serial = 0
    task_serial = 0

    def next_event_id() -> str:
        nonlocal event_serial
        event_serial += 1
        return f"E{event_serial:010d}"

    def next_task_id(loom_id: str) -> str:
        nonlocal task_serial
        task_serial += 1
        return f"T{task_serial:010d}"

    stop_by_loom_round: dict[str, int] = {loom_id: 0 for loom_id in loom_axes}
    for stop_index in range(stops):
        loom_id = f"L{(stop_index % looms) + 1:04d}"
        round_index = stop_by_loom_round[loom_id]
        stop_by_loom_round[loom_id] += 1
        variety = loom_variety[loom_id]
        axes = loom_axes[loom_id]
        start = 12_000 + round_index * 100_000 + (stop_index % 97) * 7
        duration = 5_000 + rng.randrange(0, 3_001)
        end = start + duration
        pending = stop_index >= stops - pending_stops
        fault_id = f"F{stop_index + 1:08d}"
        roll = rng.random()
        if roll < 0.70:
            cause = EVENT_WARP_BREAK
        elif roll < 0.90:
            cause = EVENT_WEFT_BREAK
        else:
            cause = EVENT_MACHINE_STOP

        report_ids: list[str] = []
        first_id = next_event_id()
        report_ids.append(first_id)
        events.append(
            _event(
                first_id,
                start,
                "ATT-01" if stop_index % 2 == 0 else "ATT-02",
                cause,
                loom_id,
                variety,
                axis_id=axes[0],
                position="1",
                fault_id=fault_id,
            )
        )
        # The second terminal report can be thousands of logical ticks later.
        second_time = min(end - 2, start + rng.randrange(300, min(4_500, duration - 2)))
        second_id = next_event_id()
        report_ids.append(second_id)
        events.append(
            _event(
                second_id,
                second_time,
                "MNT-01",
                cause,
                loom_id,
                variety,
                axis_id=axes[0],
                position="1",
                fault_id=fault_id,
                related_id=first_id,
            )
        )
        if stop_index % 5 == 0:
            extra_id = next_event_id()
            report_ids.append(extra_id)
            events.append(
                _event(
                    extra_id,
                    min(second_time + 10, end - 1),
                    "QC-01",
                    cause,
                    loom_id,
                    variety,
                    axis_id=axes[0],
                    position="1",
                    fault_id=fault_id,
                )
            )

        completion_ids: list[str] = []
        if not pending:
            complete_id = next_event_id()
            completion_ids.append(complete_id)
            events.append(
                _event(
                    complete_id,
                    end,
                    "MNT-01",
                    EVENT_MAINTENANCE_COMPLETE,
                    loom_id,
                    variety,
                    axis_id=axes[0],
                    position="1",
                    fault_id=fault_id,
                )
            )
            if stop_index % 7 == 0:
                duplicate_complete_id = next_event_id()
                completion_ids.append(duplicate_complete_id)
                events.append(
                    _event(
                        duplicate_complete_id,
                        end + 1 + rng.randrange(0, 30),
                        "QC-02",
                        EVENT_MAINTENANCE_COMPLETE,
                        loom_id,
                        variety,
                        axis_id=axes[0],
                        position="1",
                        fault_id=fault_id,
                        related_id=complete_id,
                    )
                )

        generated = len(report_ids) + len(completion_ids)
        cycle_index = 0
        in_flight: list[str] = []
        # Always leave several tasks in flight when the fault starts.
        for slot in range(min(6, max(2, task_budget // 8))):
            if generated + 2 > task_budget:
                break
            task_id = next_task_id(loom_id)
            issue_at = start - rng.randrange(1_000, 4_500)
            change_at = min(start - 1, issue_at + rng.randrange(5, 300))
            events.append(
                _event(
                    next_event_id(),
                    issue_at,
                    "ATT-01",
                    EVENT_TASK_ISSUE,
                    loom_id,
                    variety,
                    axis_id=axes[slot],
                    position=str(slot + 1),
                    task_id=task_id,
                )
            )
            events.append(
                _event(
                    next_event_id(),
                    change_at,
                    "ATT-01",
                    EVENT_BEAM_CHANGE,
                    loom_id,
                    variety,
                    axis_id=axes[slot],
                    position=str(slot + 1),
                    task_id=task_id,
                )
            )
            generated += 2
            in_flight.append(task_id)

        while generated < task_budget:
            remaining = task_budget - generated
            choose = rng.random()
            if remaining >= 3 and choose < 0.68:
                task_id = next_task_id(loom_id)
                slot = cycle_index % len(axes)
                cycle_index += 1
                issue_at = start - rng.randrange(5_000, 12_000)
                change_at = issue_at + rng.randrange(20, 500)
                complete_at = change_at + rng.randrange(20, 800)
                complete_at = min(start - 2, complete_at)
                events.append(
                    _event(
                        next_event_id(),
                        issue_at,
                        "QC-01",
                        EVENT_TASK_ISSUE,
                        loom_id,
                        variety,
                        axis_id=axes[slot],
                        position=str(slot + 1),
                        task_id=task_id,
                    )
                )
                events.append(
                    _event(
                        next_event_id(),
                        change_at,
                        "QC-01",
                        EVENT_BEAM_CHANGE,
                        loom_id,
                        variety,
                        axis_id=axes[slot],
                        position=str(slot + 1),
                        task_id=task_id,
                    )
                )
                events.append(
                    _event(
                        next_event_id(),
                        complete_at,
                        "QC-01",
                        EVENT_TASK_COMPLETE,
                        loom_id,
                        variety,
                        axis_id=axes[slot],
                        position=str(slot + 1),
                        task_id=task_id,
                    )
                )
                generated += 3
            elif remaining >= 2 and choose < 0.86:
                # A short-lived task whose completion is reported from a
                # different terminal, exercising source-independent state.
                task_id = next_task_id(loom_id)
                slot = cycle_index % len(axes)
                cycle_index += 1
                issue_at = start - rng.randrange(5_000, 10_000)
                complete_at = min(start - 2, issue_at + rng.randrange(50, 900))
                events.append(
                    _event(
                        next_event_id(),
                        issue_at,
                        "MNT-01",
                        EVENT_TASK_ISSUE,
                        loom_id,
                        variety,
                        axis_id=axes[slot],
                        position=str(slot + 1),
                        task_id=task_id,
                    )
                )
                events.append(
                    _event(
                        next_event_id(),
                        complete_at,
                        "QC-02",
                        EVENT_TASK_COMPLETE,
                        loom_id,
                        variety,
                        axis_id=axes[slot],
                        position=str(slot + 1),
                        task_id=task_id,
                    )
                )
                generated += 2
            else:
                # Duplicate task report from another source id.
                if in_flight:
                    task_id = rng.choice(in_flight)
                    slot = axes.index(
                        next(
                            (
                                axis
                                for axis in axes
                                if any(
                                    event.get("task_id") == task_id
                                    and event.get("axis_id") == axis
                                    for event in events[-12:]
                                )
                            ),
                            axes[0],
                        )
                    )
                else:
                    task_id = next_task_id(loom_id)
                    slot = 0
                at = start - rng.randrange(1, 600)
                events.append(
                    _event(
                        next_event_id(),
                        at,
                        "QC-02",
                        EVENT_BEAM_CHANGE,
                        loom_id,
                        variety,
                        axis_id=axes[slot],
                        position=str(slot + 1),
                        task_id=task_id,
                    )
                )
                generated += 1

        truth_stops.append(
            {
                "stop_id": f"F{stop_index + 1:08d}",
                "loom_id": loom_id,
                "start_time": start,
                "end_time": None if pending else end,
                "fault_type": cause,
                "report_event_ids": report_ids,
                "completion_event_ids": completion_ids,
                "in_flight_task_ids": in_flight,
                "pending": pending,
            }
        )

    # Fill to the requested event count with completed task cycles spread
    # across the existing logical-time horizon.
    fill_index = 0
    horizon = max((event["logical_time"] for event in events), default=10_000)
    while len(events) < events_target:
        loom_id = f"L{(fill_index % looms) + 1:04d}"
        variety = loom_variety[loom_id]
        axes = loom_axes[loom_id]
        task_id = next_task_id(loom_id)
        slot = fill_index % len(axes)
        issue_at = 100 + (fill_index * 37) % max(1, horizon - 2_000)
        events.append(
            _event(
                next_event_id(),
                issue_at,
                "QC-01",
                EVENT_TASK_ISSUE,
                loom_id,
                variety,
                axis_id=axes[slot],
                position=str(slot + 1),
                task_id=task_id,
            )
        )
        if len(events) < events_target:
            events.append(
                _event(
                    next_event_id(),
                    issue_at + 5,
                    "QC-01",
                    EVENT_TASK_COMPLETE,
                    loom_id,
                    variety,
                    axis_id=axes[slot],
                    position=str(slot + 1),
                    task_id=task_id,
                )
            )
        fill_index += 1

    events.sort(key=lambda row: (row["logical_time"], row["event_id"]))
    if chunk_files <= 1:
        write_jsonl(out / "events.jsonl", events)
    else:
        chunk_dir = out / "event_chunks"
        chunk_dir.mkdir(exist_ok=True)
        size = math.ceil(len(events) / chunk_files)
        for index in range(chunk_files):
            part = events[index * size : (index + 1) * size]
            if not part:
                continue
            write_jsonl(chunk_dir / f"events-{index:04d}.jsonl", part)

    write_json(out / "looms.json", loom_rows)
    write_json(out / "subscriptions.json", subscriptions)
    truth = {
        "schema": "loom-ground-truth-v1",
        "seed": seed,
        "event_count": len(events),
        "loom_count": looms,
        "stop_count": stops,
        "pending_stop_count": pending_stops,
        "stops": truth_stops,
    }
    write_json(out / "ground_truth.json", truth)
    return {
        "event_count": len(events),
        "loom_count": looms,
        "stop_count": stops,
        "pending_stop_count": pending_stops,
        "output_dir": str(out),
    }
