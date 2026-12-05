"""Interactive local rehearsal view.

The loaded Level and ObstacleTimeline are treated as immutable snapshots.  A
``load`` command parses a complete replacement before swapping it in; advancing
time only recalculates a view.
"""

from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path
from typing import Any, TextIO

from .engine import StageEngine
from .level import Level, parse_level
from .model import Mission, PathResult
from .obstacles import ObstacleTimeline


class DemoSession:
    def __init__(self, sample: dict[str, Any]) -> None:
        level = parse_level(sample)
        self.level: Level = level
        self.timeline: ObstacleTimeline = ObstacleTimeline.from_level(level)
        self.current_time = 0
        self.engine = StageEngine(level, self.timeline)

    @classmethod
    def from_file(cls, path: str | Path) -> "DemoSession":
        source = Path(path)
        sample = json.loads(source.read_text(encoding="utf-8"))
        return cls(sample)

    def load(self, path: str | Path) -> str:
        source = Path(path)
        sample = json.loads(source.read_text(encoding="utf-8"))
        new_level = parse_level(sample)
        new_timeline = ObstacleTimeline.from_level(new_level)
        new_engine = StageEngine(new_level, new_timeline)
        self.level = new_level
        self.timeline = new_timeline
        self.engine = new_engine
        self.current_time = 0
        return f"loaded {new_level.name} (seed={new_level.seed})"

    def mission(self, task_id: str | None = None) -> Mission:
        if not self.level.missions:
            raise ValueError("the loaded sample has no tasks")
        if task_id is None:
            return self.level.missions[0]
        for mission in self.level.missions:
            if mission.task_id == task_id:
                return mission
        raise KeyError(f"unknown task: {task_id}")

    def advance_to(self, time: int) -> int:
        if time < 0:
            raise ValueError("logical time must be non-negative")
        if time > self.level.timeline_end:
            raise ValueError(
                f"logical time {time} exceeds timeline_end {self.level.timeline_end}"
            )
        self.current_time = int(time)
        return self.current_time

    def advance(self, delta: int = 1) -> int:
        return self.advance_to(self.current_time + int(delta))

    def next_event_time(self) -> int | None:
        return self.timeline.next_boundary(self.current_time)

    def plan(self, task_id: str | None = None, time: int | None = None) -> PathResult:
        mission = self.mission(task_id)
        effective_time = self.current_time if time is None else int(time)
        effective_time = max(effective_time, mission.start_time)
        return self.engine.plan(
            mission.start,
            mission.goal,
            effective_time,
            mission.task_id,
        )

    def compare(self, path: str | Path) -> dict[str, Any]:
        other = DemoSession.from_file(path)
        current_tasks = {mission.task_id: mission for mission in self.level.missions}
        comparisons: list[dict[str, Any]] = []
        for task_id in sorted(
            set(current_tasks).intersection(
                mission.task_id for mission in other.level.missions
            )
        ):
            left_mission = current_tasks[task_id]
            left = self.engine.plan(
                left_mission.start,
                left_mission.goal,
                max(self.current_time, left_mission.start_time),
                task_id,
            )
            right_mission = other.mission(task_id)
            right = other.engine.plan(
                right_mission.start,
                right_mission.goal,
                max(other.current_time, right_mission.start_time),
                task_id,
            )
            comparisons.append(
                {
                    "task_id": task_id,
                    "sample_a": {
                        "status": left.status,
                        "classification": left.classification,
                        "point_count": len(left.points),
                        "region_sequence": list(left.region_sequence),
                        "attribution_sources": [
                            item.source_id for item in left.attributions
                        ],
                    },
                    "sample_b": {
                        "status": right.status,
                        "classification": right.classification,
                        "point_count": len(right.points),
                        "region_sequence": list(right.region_sequence),
                        "attribution_sources": [
                            item.source_id for item in right.attributions
                        ],
                    },
                }
            )
        return {
            "sample_a": {"name": self.level.name, "seed": self.level.seed},
            "sample_b": {"name": other.level.name, "seed": other.level.seed},
            "logical_time": self.current_time,
            "tasks": comparisons,
        }

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.level.name,
            "seed": self.level.seed,
            "size": [self.level.width, self.level.height],
            "logical_time": self.current_time,
            "timeline_end": self.level.timeline_end,
            "tasks": [mission.task_id for mission in self.level.missions],
            "dynamic_sources": [dict(item) for item in self.timeline.source_summary()],
            "event_boundaries": list(self.timeline.event_boundaries()),
        }


def format_path(result: PathResult) -> str:
    lines = [
        f"{result.task_id}: {result.status}/{result.classification}",
        f"  start={result.start} goal={result.goal} time={result.start_time}",
        f"  regions={list(result.region_sequence)} points={len(result.points)}",
    ]
    if result.points:
        lines.append(
            "  path="
            + " ".join(f"({p.x},{p.y})@{p.time}" for p in result.points)
        )
    if result.attributions:
        lines.append("  attribution:")
        for item in result.attributions:
            lines.append(
                "    "
                f"{item.source_id} R{item.region_id} "
                f"[{item.active_start},{item.active_end}] "
                f"segment={item.segment_start}..{item.segment_end} "
                f"{item.classification}"
            )
    return "\n".join(lines)


_HELP = """commands:
  help                         show this text
  level                        show loaded sample summary
  tasks                        list task ids
  events                       list dynamic sources and boundaries
  time <t>                     set logical time without mutating the sample
  next [ticks]                 advance to the next event boundary (or by ticks)
  path <task_id> [time]        plan and display the current path
  attr <task_id>               display current blockage attribution
  load <sample.json>           atomically load another sample
  compare <sample.json>        compare another sample without changing this one
  quit                         leave the demo
"""


def _print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def run_command(session: DemoSession, line: str) -> tuple[bool, object]:
    parts = shlex.split(line)
    if not parts:
        return True, ""
    command = parts[0].lower()
    if command in ("quit", "exit", "q"):
        return False, ""
    if command in ("help", "?"):
        return True, _HELP.rstrip()
    if command == "level":
        return True, session.summary()
    if command == "tasks":
        return True, [
            {
                "task_id": mission.task_id,
                "start": list(mission.start),
                "goal": list(mission.goal),
                "start_time": mission.start_time,
                "withhold_sources": list(mission.withhold_sources),
            }
            for mission in session.level.missions
        ]
    if command == "events":
        return True, {
            "logical_time": session.current_time,
            "active_pieces": [
                {
                    "source_id": piece.source_id,
                    "obstacle_id": piece.obstacle_id,
                    "region_id": piece.region_id,
                    "active_interval": [piece.start, piece.end],
                    "bbox": piece.bbox.as_list(),
                }
                for piece in session.timeline.active_pieces(session.current_time)
            ],
            "next_boundary": session.next_event_time(),
            "sources": [dict(item) for item in session.timeline.source_summary()],
        }
    if command == "time":
        if len(parts) != 2:
            raise ValueError("usage: time <logical_t>")
        session.advance_to(int(parts[1]))
        return True, {"logical_time": session.current_time}
    if command == "next":
        if len(parts) == 2:
            session.advance(int(parts[1]))
        else:
            boundary = session.next_event_time()
            if boundary is None:
                raise ValueError("no later event boundary")
            session.advance_to(boundary)
        return True, {"logical_time": session.current_time}
    if command in ("path", "attr"):
        task_id = parts[1] if len(parts) > 1 else None
        time = None
        if command == "path" and len(parts) > 2:
            time = int(parts[2])
        result = session.plan(task_id, time)
        if command == "attr":
            return True, [item.as_dict() for item in result.attributions]
        return True, format_path(result)
    if command == "load":
        if len(parts) != 2:
            raise ValueError("usage: load <sample.json>")
        return True, session.load(parts[1])
    if command == "compare":
        if len(parts) != 2:
            raise ValueError("usage: compare <sample.json>")
        return True, session.compare(parts[1])
    raise ValueError(f"unknown command: {command}")


def repl(session: DemoSession, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    stdout.write("shadow-stage demo. Type 'help' for commands.\n")
    stdout.flush()
    while True:
        stdout.write("stage> ")
        stdout.flush()
        line = stdin.readline()
        if not line:
            break
        line = line.rstrip("\n")
        try:
            keep_going, value = run_command(session, line)
        except (KeyError, ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
            stdout.write(f"error: {exc}\n")
            continue
        if not keep_going:
            break
        if isinstance(value, str):
            if value:
                stdout.write(value + "\n")
        else:
            _print_json(value)

