"""Deterministic fixed-seed exhibition-level fixture generator."""

from __future__ import annotations

import argparse
import copy
import random
from pathlib import Path
from typing import Any

from .engine import analyze_level
from .loader import load_level
from .serialization import sha256_json, write_json


WIDTH = 13
HEIGHT = 8


def build_level_config(seed: int) -> dict[str, Any]:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    rng = random.Random(seed)

    player_path = [
        (1, 6),
        (2, 6),
        (3, 6),
        (4, 6),
        (5, 6),
        (6, 6),
        (7, 6),
        (7, 5),
        (7, 4),
        (7, 3),
        (7, 2),
        (7, 1),
        (8, 1),
        (9, 1),
        (10, 1),
        (9, 1),
        (8, 1),
        (9, 1),
        (8, 1),
        (7, 1),
        (6, 1),
        (7, 1),
        (8, 1),
        (9, 1),
        (10, 1),
    ]
    patrol_path = [
        (6, 2),
        (5, 2),
        (4, 2),
        (4, 3),
        (4, 4),
        (4, 5),
        (4, 6),
        (5, 6),
        (6, 6),
        (6, 5),
        (6, 4),
        (6, 3),
        (7, 3),
        (7, 4),
        (7, 5),
        (7, 6),
        (8, 6),
        (8, 5),
        (8, 4),
        (8, 3),
        (9, 3),
        (9, 2),
        (9, 1),
        (9, 2),
        (9, 1),
    ]
    if len(player_path) != len(patrol_path):
        raise AssertionError("generated routes must have equal lengths")

    protected = set(player_path) | set(patrol_path) | {(10, 1), (1, 4), (7, 1)}
    fixed_obstacles = {
        # Outer gallery walls.
        *((x, 0) for x in range(WIDTH)),
        *((x, HEIGHT - 1) for x in range(WIDTH)),
        *((0, y) for y in range(HEIGHT)),
        *((WIDTH - 1, y) for y in range(HEIGHT)),
        # West plinth and the display-case partition below the handoff case.
        (2, 3),
        (2, 4),
        (2, 5),
        (10, 3),
        (10, 4),
        (10, 5),
    }
    candidate_obstacles = [
        (x, y)
        for y in range(1, HEIGHT - 1)
        for x in range(1, WIDTH - 1)
        if (x, y) not in protected
    ]
    extra_count = 2 + (seed % 4)
    extra_obstacles = set(rng.sample(candidate_obstacles, extra_count))
    obstacles = sorted(fixed_obstacles | extra_obstacles)

    directions = _directions_for_path(patrol_path)
    directions[-1] = "E"

    times: list[float] = [0.0]
    for _ in range(1, len(player_path)):
        times.append(times[-1] + rng.choice((2.0, 2.5, 3.0)))

    events: list[dict[str, Any] | None] = [None for _ in player_path]
    events[2] = {"type": "enter_channel", "channel_id": "C1", "channel": "C1"}
    events[24] = {
        "type": "handoff_complete",
        "target_id": "case_handoff",
        "channel_id": "C3",
    }
    player_sequence = [
        {
            "step": index,
            "time": times[index],
            "position": list(position),
            "event": events[index],
        }
        for index, position in enumerate(player_path)
    ]

    bottom_corridor = [(x, 6) for x in range(1, WIDTH - 1)]
    west_corridor = [(1, y) for y in range(1, HEIGHT - 1)]
    display_corridor = [(x, 1) for x in range(1, WIDTH - 1)]

    config: dict[str, Any] = {
        "schema_version": "1.0",
        "seed": seed,
        "metadata": {
            "name": "夜间借展巡展固定样本",
            "description": "展柜走廊折返、分区记忆抑制与巡逻视线样本",
            "generator": "patrol_hint.generator",
        },
        "grid": {
            "width": WIDTH,
            "height": HEIGHT,
            "cells": _grid_rows(obstacles),
        },
        "obstacles": [list(point) for point in obstacles],
        "channels": {
            "C1": {"cells": [list(point) for point in bottom_corridor], "name": "南侧通道"},
            "C2": {"cells": [list(point) for point in west_corridor], "name": "西侧通道"},
            "C3": {"cells": [list(point) for point in display_corridor], "name": "展柜走廊"},
        },
        "targets": [
            {
                "id": "case_handoff",
                "kind": "display",
                "position": [10, 1],
                "channel_id": "C3",
                "importance": 3,
                "base_score": 33.0,
                "urgency_per_step": 5.0,
                "max_score": 100.0,
                "memory_suppression": 0.55,
                "label": "借展藏品交接展柜",
            },
            {
                "id": "channel_west",
                "kind": "channel",
                "position": [1, 4],
                "channel_id": "C2",
                "importance": 1,
                "base_score": 12.0,
                "urgency_per_step": 1.2,
                "max_score": 100.0,
                "memory_suppression": 0.30,
                "label": "西侧通道",
            },
            {
                "id": "channel_display",
                "kind": "channel",
                "position": [7, 1],
                "channel_id": "C3",
                "importance": 2,
                "base_score": 18.0,
                "urgency_per_step": 1.4,
                "max_score": 100.0,
                "memory_suppression": 0.40,
                "label": "展柜走廊",
            },
        ],
        "explored": [[1, 6], [2, 6], [1, 5], [2, 6]],
        "vision": {
            "range_cells": 12.0,
            "half_angle_degrees": 65.0,
            "corner_touch_blocks": True,
            "edge_touch_blocks": True,
        },
        "alert": {
            "gain_per_visible_step": 12.0,
            "same_cell_gain_multiplier": 1.5,
            "stationary_decay_per_step": 3.0,
            "unseen_decay_per_step": 1.5,
            "disengaged_after_steps": 4,
            "disengaged_decay_per_step": 7.0,
            "maximum": 100.0,
            "round_digits": 6,
            "thresholds": {"light": 30.0, "focus": 60.0, "converge": 85.0},
        },
        "memory": {
            "suppression": 0.45,
            "auto_explore_player": True,
            "explore_channels_on_enter": True,
        },
        "hint_budget": {
            "total": 4,
            "per_step": 1,
            "cooldown_steps": 2,
            "thresholds": {"light": 40.0, "focus": 65.0, "converge": 85.0},
            "labels": {
                "light": "轻提示",
                "focus": "重点提示",
                "converge": "收束提示",
            },
        },
        "patrol": {
            "positions": [list(position) for position in patrol_path],
            "directions": directions,
            "times": times,
        },
        "player": player_sequence,
    }
    return config


def generate_fixture(seed: int, output_dir: str | Path) -> dict[str, Any]:
    config = build_level_config(seed)
    level = load_level(config)
    analysis = analyze_level(level)
    truth = _build_truth(config, analysis)
    output = Path(output_dir)

    files: dict[str, Any] = {
        "level.json": config,
        "grid.json": config["grid"],
        "obstacles.json": {
            "cells": config["obstacles"],
            "policy": {
                "cell_model": "closed",
                "corner_touch_blocks": True,
                "edge_touch_blocks": True,
            },
        },
        "channels.json": config["channels"],
        "targets.json": config["targets"],
        "patrol.json": config["patrol"],
        "player_sequence.json": config["player"],
        "explored.json": config["explored"],
        "hint_budget.json": config["hint_budget"],
        "truth.json": truth,
    }
    hashes: dict[str, str] = {}
    for filename, value in files.items():
        hashes[filename] = write_json(output / filename, value)

    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "files": hashes,
        "config_sha256": sha256_json(config),
        "generator": "patrol_hint.generator",
        "deterministic": True,
    }
    write_json(output / "manifest.json", manifest)
    return manifest


def _build_truth(config: dict[str, Any], analysis: dict[str, Any]) -> dict[str, Any]:
    visibility = [
        {
            "step": record["step"],
            "visible": record["visible"],
            "reason": record["reason"],
            "blocker": record["blocker"],
            "degenerate": record["degenerate"],
            "ray": record["visibility"]["ray"],
        }
        for record in analysis["timeline"]
    ]
    alerts = [
        {
            "step": record["step"],
            "alert": record["alert_value"],
            "alert_state": record["alert"]["alert_state"],
            "decay_applied": record["alert"]["decay_applied"],
            "bounded": record["alert"]["bounded"],
        }
        for record in analysis["timeline"]
    ]
    prompts = [
        {
            "step": record["step"],
            "memory_hits": record["memory_hits"],
            "prompt_scores": {
                score["target_id"]: score["prompt_score"]
                for score in record["prompt_scores"]
            },
            "hint_level": record["hint_level"],
            "delayed_candidates": record["delayed_candidates"],
        }
        for record in analysis["timeline"]
    ]
    return {
        "schema_version": "1.0",
        "seed": config["seed"],
        "config_sha256": sha256_json(config),
        "visibility_reference": visibility,
        "alert_reference": alerts,
        "prompt_reference": prompts,
        "hint_timeline": copy.deepcopy(analysis["hint_timeline"]),
        "summary": copy.deepcopy(analysis["summary"]),
        "notes": {
            "visibility": "Closed-cell supercover ray; same-cell visible; corner/edge touches block.",
            "alert": "Visible steps gain; hidden steps decay by stationary/unseen and disengaged terms.",
            "memory": "Explored target cells apply configured suppression to prompt score.",
        },
    }


def _directions_for_path(path: list[tuple[int, int]]) -> list[str]:
    directions: list[str] = []
    for index, current in enumerate(path):
        if index + 1 < len(path):
            nxt = path[index + 1]
            dx = _sign(nxt[0] - current[0])
            dy = _sign(nxt[1] - current[1])
            directions.append(_direction_name(dx, dy))
        else:
            directions.append(directions[-1] if directions else "E")
    return directions


def _sign(value: int) -> int:
    return 1 if value > 0 else (-1 if value < 0 else 0)


def _direction_name(dx: int, dy: int) -> str:
    mapping = {
        (1, 0): "E",
        (1, 1): "SE",
        (0, 1): "S",
        (-1, 1): "SW",
        (-1, 0): "W",
        (-1, -1): "NW",
        (0, -1): "N",
        (1, -1): "NE",
    }
    return mapping[(dx, dy)]


def _grid_rows(obstacles: list[tuple[int, int]]) -> list[list[int]]:
    blocked = set(obstacles)
    return [
        [1 if (x, y) in blocked else 0 for x in range(WIDTH)]
        for y in range(HEIGHT)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a deterministic fixed-seed exhibition patrol fixture."
    )
    parser.add_argument("--seed", type=int, default=42, help="integer fixture seed")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="output directory (default: levels/seed_<seed>)",
    )
    args = parser.parse_args(argv)
    output = args.output or Path("levels") / f"seed_{args.seed}"
    manifest = generate_fixture(args.seed, output)
    print(
        f"generated seed={args.seed} at {output} "
        f"(config_sha256={manifest['config_sha256']})",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
