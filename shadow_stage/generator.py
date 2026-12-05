"""Deterministic stage and event sample generator."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .level import parse_level


def canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        separators=(",", ": "),
    ) + "\n"


def sample_digest(sample: dict[str, Any]) -> str:
    payload = json.dumps(
        sample,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def generate_sample(seed: int = 20261206, name: str | None = None) -> dict[str, Any]:
    """Build the fixed-seed rehearsal sample.

    The template deliberately places:

    * a gate obstacle spanning two regions and leaving exactly one early lane;
    * a station actor directly on a short corridor;
    * a permanently active door mechanism that fully cuts off the far side;
    * a target cell occupied by a static wall.
    """

    width = 30
    height = 16
    seed = int(seed)
    stage_name = name or f"shadow-stage-{seed}"

    region_rows: list[str] = []
    for y in range(height):
        row_region = y // 8
        row = "".join(str(row_region * 5 + x // 6) for x in range(width))
        region_rows.append(row)

    walls: list[dict[str, Any]] = [
        {"id": "W_BORDER_TOP", "bbox": [0, 0, width - 1, 0]},
        {"id": "W_BORDER_BOTTOM", "bbox": [0, height - 1, width - 1, height - 1]},
        {"id": "W_BORDER_LEFT", "bbox": [0, 0, 0, height - 1]},
        {"id": "W_BORDER_RIGHT", "bbox": [width - 1, 0, width - 1, height - 1]},
        {"id": "W_GATE_TOP", "bbox": [12, 1, 12, 5]},
        {"id": "W_GATE_BOTTOM", "bbox": [12, 10, 12, height - 2]},
        {"id": "W_DOOR_TOP", "bbox": [24, 1, 24, 6]},
        {"id": "W_DOOR_BOTTOM", "bbox": [24, 9, 24, height - 2]},
        {"id": "W_SUFFIX_LANE", "bbox": [16, 2, 16, 8]},
        {"id": "W_TARGET_BLOCK", "bbox": [9, 11, 9, height - 2]},
    ]

    blocked_cells: set[tuple[int, int]] = set()
    for wall in walls:
        min_x, min_y, max_x, max_y = wall["bbox"]
        for y in range(min_y, max_y + 1):
            for x in range(min_x, max_x + 1):
                blocked_cells.add((x, y))

    walkable_rows = [
        "".join("#" if (x, y) in blocked_cells else "." for x in range(width))
        for y in range(height)
    ]

    gate_start = 6 + (seed % 3)
    gate_end = 28 + (seed % 4)
    actor_end = 12 + (seed % 5)
    goal_x = 20 + (seed % 2)

    mechanisms = [
        {
            "id": "M_GATE",
            "bbox": [11, 6, 13, 7],
            "blocked_intervals": [[gate_start, gate_end]],
            "state": "open",
        },
        {
            "id": "M_DOOR",
            "bbox": [23, 7, 25, 8],
            "blocked_intervals": [[0, 100]],
            "state": "open",
        },
    ]
    actors = [
        {
            "id": "A_STATION",
            "bbox": [3, 12, 4, 12],
            "station_intervals": [[0, actor_end]],
        }
    ]

    tasks = [
        {
            "id": "T_GATE_DETOUR",
            "start": [2, 7],
            "goal": [goal_x, 7],
            "start_time": 0,
            "withhold_sources": ["M_GATE"],
            "scenario": "mechanism insertion; local detour",
        },
        {
            "id": "T_DOOR_CUTOFF",
            "start": [2, 7],
            "goal": [27, 7],
            "start_time": gate_end + 2,
            "scenario": "full truncation by cross-region mechanism",
        },
        {
            "id": "T_TARGET_WALL",
            "start": [2, 7],
            "goal": [9, 13],
            "start_time": 0,
            "scenario": "target cell itself is unwalkable",
        },
        {
            "id": "T_ACTOR_DETOUR",
            "start": [1, 12],
            "goal": [5, 12],
            "start_time": 0,
            "withhold_sources": ["A_STATION"],
            "scenario": "station insertion; local detour",
        },
        {
            "id": "T_ACTOR_CLEAR",
            "start": [1, 12],
            "goal": [5, 12],
            "start_time": actor_end + 3,
            "scenario": "same corridor after the actor leaves",
        },
    ]

    sample = {
        "format": "shadow-stage/v1",
        "name": stage_name,
        "seed": seed,
        "width": width,
        "height": height,
        "walkable": walkable_rows,
        "regions": region_rows,
        "walls": walls,
        "mechanisms": mechanisms,
        "actors": actors,
        "tasks": tasks,
        "timeline_end": 100,
        "generator": {
            "template": "cross-region-gate-and-station",
            "gate_interval": [gate_start, gate_end],
            "actor_interval": [0, actor_end],
        },
    }

    # Fail early if the deterministic template ever drifts out of schema.
    parse_level(sample)
    return sample


def write_sample(
    sample: dict[str, Any],
    path: str | Path,
) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(canonical_json(sample), encoding="utf-8")
    return output


def generate_and_write(
    seed: int,
    path: str | Path,
    name: str | None = None,
) -> dict[str, Any]:
    sample = generate_sample(seed=seed, name=name)
    write_sample(sample, path)
    return sample

