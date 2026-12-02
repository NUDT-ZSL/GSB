#!/usr/bin/env python3
"""Generate a deterministic joint-angle-derived combo drill and its key truth."""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path
from typing import Any, Dict, List, Tuple

from combo_engine import (
    CAUSE_EARLY,
    CAUSE_LATE,
    CAUSE_UNCANCELABLE,
    dump_json,
)


MOVE_IDS = ("JAB", "CROSS", "HOOK")


def _angle_profile(seed: int, move_id: str) -> Tuple[Dict[str, Any], List[Dict[str, float]]]:
    rng = random.Random(f"{seed}:{move_id}")
    peak = rng.randint(8, 10)
    sigma = rng.uniform(1.05, 1.35)
    base = rng.uniform(18.0, 28.0)
    amplitude = rng.uniform(42.0, 56.0)
    angles = []
    for frame in range(1, 26):
        value = base + amplitude * math.exp(-0.5 * ((frame - peak) / sigma) ** 2)
        angles.append({"frame": frame, "angle": round(value, 6)})
    maximum = max(item["angle"] for item in angles)
    threshold_ratio = 0.72
    threshold = maximum * threshold_ratio
    active_frames = [
        int(item["frame"]) for item in angles if item["angle"] >= threshold
    ]
    hit_start = min(active_frames)
    hit_end = max(active_frames)
    startup = hit_start - 1
    cancel_start = max(hit_start + 1, hit_end - 1)
    cancel_end = hit_end + 4
    recovery = rng.randint(6, 8)
    profile = {
        "peak_frame": peak,
        "peak_angle": round(maximum, 6),
        "threshold_ratio": threshold_ratio,
        "detected_active_frames": active_frames,
        "derived": {
            "hit_window": {"start": hit_start, "end": hit_end},
            "startup_frames": startup,
            "cancel_window": {"start": cancel_start, "end": cancel_end},
            "recovery_frames": recovery,
        },
    }
    return profile, angles


def _move_table(seed: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    profiles: Dict[str, Any] = {}
    moves = []
    for move_id in MOVE_IDS:
        profile, angles = _angle_profile(seed, move_id)
        derived = profile["derived"]
        transitions = []
        if move_id == "JAB":
            transitions = ["CROSS"]
        elif move_id == "CROSS":
            transitions = ["HOOK"]
        moves.append(
            {
                "id": move_id,
                "name": move_id.title(),
                "startup_frames": derived["startup_frames"],
                "hit_window": derived["hit_window"],
                "cancel_window": derived["cancel_window"],
                "recovery_frames": derived["recovery_frames"],
                "transitions": transitions,
                "buffer_frames": 4,
            }
        )
        profiles[move_id] = {"profile": profile, "angle_sequence": angles}
    joint_angles = {
        "seed": seed,
        "coordinate": "elbow_flexion_degrees",
        "moves": profiles,
    }
    table = {
        "seed": seed,
        "generator": "joint_angle_threshold_v1",
        "buffer_frames": 4,
        "moves": moves,
    }
    return table, joint_angles


def _expected(
    result: str, *, release_frame: int | None = None, cause: str | None = None
) -> Dict[str, Any]:
    item: Dict[str, Any] = {"result": result}
    if release_frame is not None:
        item["release_frame"] = release_frame
    if cause is not None:
        item["cause"] = cause
    return item


def _build_inputs(seed: int, table: Dict[str, Any]) -> Dict[str, Any]:
    by_id = {}
    for move in table["moves"]:
        by_id[move["id"]] = move
    buffer_frames = table["buffer_frames"]
    jab = by_id["JAB"]
    cross = by_id["CROSS"]
    hook = by_id["HOOK"]
    jab_hit_start = jab["hit_window"]["start"]
    jab_hit_end = jab["hit_window"]["end"]
    jab_cancel_start = jab["cancel_window"]["start"]
    jab_cancel_end = jab["cancel_window"]["end"]
    cross_hit_start = cross["hit_window"]["start"]
    cross_cancel_start = cross["cancel_window"]["start"]
    hook_hit_start = hook["hit_window"]["start"]

    pending: List[Dict[str, Any]] = []

    def add(
        student_id: str,
        ordinal: int,
        frame: int,
        move_key: str,
        expected: Dict[str, Any],
    ) -> None:
        pending.append(
            {
                "student_id": student_id,
                "student_order": ordinal,
                "frame": frame,
                "move_key": move_key,
                "expected": expected,
            }
        )

    add(
        "S01_EARLY",
        0,
        jab_hit_start - (buffer_frames + 1),
        "JAB",
        _expected("expired", cause=CAUSE_EARLY),
    )
    add(
        "S01_EARLY",
        1,
        jab_hit_start - 2,
        "JAB",
        _expected("hit_via_buffer", release_frame=jab_hit_start),
    )
    add(
        "S01_EARLY",
        2,
        jab_hit_start,
        "JAB",
        _expected("hit"),
    )
    add(
        "S01_EARLY",
        3,
        jab_hit_start,
        "JAB",
        _expected("duplicate", cause="duplicate_same_frame"),
    )
    add(
        "S01_EARLY",
        4,
        jab_hit_end + buffer_frames,
        "JAB",
        _expected(
            "hit_via_buffer", release_frame=jab_hit_end + buffer_frames
        ),
    )
    add(
        "S01_EARLY",
        5,
        jab_hit_end + buffer_frames + 1,
        "JAB",
        _expected("expired", cause=CAUSE_LATE),
    )

    cross_abs_start = jab_cancel_start
    add(
        "S02_CANCEL",
        0,
        jab_hit_start,
        "JAB",
        _expected("hit"),
    )
    add(
        "S02_CANCEL",
        1,
        cross_abs_start,
        "CROSS",
        _expected("transition"),
    )
    cross_abs_hit = cross_abs_start + cross_hit_start - 1
    add(
        "S02_CANCEL",
        2,
        cross_abs_hit,
        "CROSS",
        _expected("hit"),
    )
    cross_cancel_abs = cross_abs_start + cross_cancel_start - 1
    add(
        "S02_CANCEL",
        3,
        cross_cancel_abs,
        "HOOK",
        _expected("transition"),
    )
    add(
        "S02_CANCEL",
        4,
        cross_cancel_abs,
        "HOOK",
        _expected("duplicate", cause="duplicate_same_frame"),
    )
    hook_abs_hit = cross_cancel_abs + hook_hit_start - 1
    add(
        "S02_CANCEL",
        5,
        hook_abs_hit,
        "HOOK",
        _expected("hit"),
    )

    add(
        "S03_UNCANCEL",
        0,
        2,
        "CROSS",
        _expected("uncancelable", cause=CAUSE_UNCANCELABLE),
    )
    add(
        "S03_UNCANCEL",
        1,
        jab_hit_start,
        "JAB",
        _expected("hit"),
    )
    add(
        "S03_UNCANCEL",
        2,
        jab_cancel_end + 1,
        "CROSS",
        _expected("uncancelable", cause=CAUSE_UNCANCELABLE),
    )

    pending.sort(
        key=lambda item: (
            item["frame"],
            item["student_id"],
            item["student_order"],
        )
    )
    for input_index, item in enumerate(pending):
        item["input_index"] = input_index
        del item["student_order"]
    return {
        "seed": seed,
        "generator": "joint_angle_threshold_v1",
        "schema_version": 1,
        "buffer_frames": buffer_frames,
        "players": [
            {
                "student_id": "S01_EARLY",
                "start_frame": 1,
                "move_order": ["JAB"],
            },
            {
                "student_id": "S02_CANCEL",
                "start_frame": 1,
                "move_order": ["JAB", "CROSS", "HOOK"],
            },
            {
                "student_id": "S03_UNCANCEL",
                "start_frame": 1,
                "move_order": ["JAB", "CROSS"],
            },
        ],
        "inputs": pending,
    }


def generate(seed: int, output_dir: str | Path) -> Dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    table, joint_angles = _move_table(seed)
    inputs = _build_inputs(seed, table)
    paths = {
        "moves": output / "moves.json",
        "inputs": output / "inputs.json",
        "joint_angles": output / "joint_angles.json",
    }
    dump_json(paths["moves"], table)
    dump_json(paths["inputs"], inputs)
    dump_json(paths["joint_angles"], joint_angles)
    return paths


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42, help="deterministic sample seed")
    parser.add_argument(
        "--out-dir",
        default=".",
        help="directory for moves.json, inputs.json and joint_angles.json",
    )
    args = parser.parse_args()
    paths = generate(args.seed, args.out_dir)
    for label, path in paths.items():
        print(f"{label}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

