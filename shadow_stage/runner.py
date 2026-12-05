"""Deterministic end-to-end rehearsal recording."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .engine import StageEngine
from .generator import canonical_json, sample_digest
from .level import parse_level
from .obstacles import ObstacleTimeline


def _round_times(level: Any) -> tuple[int, ...]:
    timeline = ObstacleTimeline.from_level(level)
    values = {0, level.timeline_end}
    values.update(timeline.event_boundaries())
    values.update(mission.start_time for mission in level.missions)
    return tuple(sorted(value for value in values if 0 <= value <= level.timeline_end))


def _compact_result(result: Any) -> dict[str, Any]:
    return result.as_dict(include_raw=False)


def run_sample(
    sample: dict[str, Any],
    *,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    level = parse_level(sample)
    timeline = ObstacleTimeline.from_level(level)
    full_engine = StageEngine(level, timeline)
    checkpoint_times = _round_times(level)
    task_records: list[dict[str, Any]] = []

    for mission in level.missions:
        initial = full_engine.plan_mission(mission)
        record: dict[str, Any] = {
            "task_id": mission.task_id,
            "scenario": mission.withhold_sources,
            "start": list(mission.start),
            "goal": list(mission.goal),
            "start_time": mission.start_time,
            "initial_path": _compact_result(initial),
        }

        if mission.withhold_sources:
            baseline_timeline = timeline.without_sources(mission.withhold_sources)
            baseline_engine = StageEngine(level, baseline_timeline)
            baseline = baseline_engine.plan_mission(mission)
            inserted_pieces = timeline.pieces_for_sources(mission.withhold_sources)
            replan = baseline_engine.replan(baseline, inserted_pieces)
            record["insertion"] = {
                "withheld_sources": list(mission.withhold_sources),
                "baseline_path": _compact_result(baseline),
                "replan": replan.as_dict(include_raw=False),
            }

        rounds: list[dict[str, Any]] = []
        for current_time in checkpoint_times:
            effective_start = max(current_time, mission.start_time)
            result = full_engine.plan(
                mission.start,
                mission.goal,
                effective_start,
                mission.task_id,
            )
            rounds.append(
                {
                    "logical_time": current_time,
                    "effective_start_time": effective_start,
                    "path": _compact_result(result),
                }
            )
        record["rounds"] = rounds
        task_records.append(record)

    def count(classification: str) -> int:
        return sum(
            1
            for task in task_records
            if task["initial_path"]["classification"] == classification
        )

    repaired = sum(
        1
        for task in task_records
        if task.get("insertion", {}).get("replan", {}).get("status") == "repaired"
    )
    failed_replans = sum(
        1
        for task in task_records
        if task.get("insertion", {}).get("replan", {}).get("status") == "failed"
    )
    record: dict[str, Any] = {
        "format": "shadow-stage-record/v1",
        "sample": {
            "name": level.name,
            "seed": level.seed,
            "digest": sample_digest(sample),
            "width": level.width,
            "height": level.height,
            "timeline_end": level.timeline_end,
        },
        "graph": {
            "fine_nodes": len(level.index.fine_nodes),
            "fine_passable_nodes": len(level.walkable_cells),
            "coarse_nodes": len(level.index.region_nodes),
            "coarse_edges": sum(
                len(node.neighbors) for node in level.index.region_nodes.values()
            )
            // 2,
        },
        "dynamic_obstacles": {
            "source_count": len({piece.source_id for piece in timeline.pieces}),
            "piece_count": len(timeline.pieces),
            "sources": [dict(item) for item in timeline.source_summary()],
        },
        "checkpoint_times": list(checkpoint_times),
        "tasks": task_records,
        "summary": {
            "task_count": len(task_records),
            "initial_reachable": sum(
                1 for task in task_records if task["initial_path"]["status"] == "reachable"
            ),
            "initial_unreachable": sum(
                1 for task in task_records if task["initial_path"]["status"] == "unreachable"
            ),
            "local_detours": count("local_detour"),
            "target_unwalkable": count("target_unwalkable"),
            "path_fully_truncated": count("path_fully_truncated"),
            "replans_repaired": repaired,
            "replans_failed": failed_replans,
        },
    }

    if output_path is not None:
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(canonical_json(record), encoding="utf-8")
    return record


def run_sample_file(
    sample_path: str | Path,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    source = Path(sample_path)
    sample = json.loads(source.read_text(encoding="utf-8"))
    if output_path is None:
        output_path = Path("records") / f"{source.stem}.record.json"
    return run_sample(sample, output_path=output_path)

