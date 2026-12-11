#!/usr/bin/env python3
"""Generate deterministic fish short-track ledgers and their full grid."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from oracle import aggregate_ledger, write_facts


POOLS = [f"P{index:02d}" for index in range(1, 25)]
SLOTS = [f"T{index:02d}" for index in range(1, 7)]
BAD_CELLS = [
    ("P02", "T06"),
    ("P03", "T02"),
    ("P08", "T06"),
    ("P11", "T01"),
    ("P12", "T05"),
    ("P14", "T04"),
    ("P17", "T03"),
    ("P19", "T02"),
    ("P20", "T05"),
    ("P22", "T02"),
]
MISSING_CELLS = [("P12", "T05"), ("P19", "T02")]


@dataclass
class CellTruth:
    total_fish: int = 0
    active_fish: int = 0
    zero_active_fish: int = 0
    single_segment_fish: int = 0
    bad_segments: int = 0
    rows: int = 0


def stable_random(*parts: object) -> random.Random:
    digest = hashlib.blake2b(
        "|".join(str(part) for part in parts).encode("utf-8"), digest_size=8
    ).digest()
    return random.Random(int.from_bytes(digest, "big"))


def profile(profile_name: str, seed: int) -> dict:
    if profile_name == "base":
        return {
            "tracks": 12,
            "fish_base": 580,
            "fish_span": 126,
            "drift_pools": {"P07": (37, 0.30), "P08": (49, 0.13)},
        }
    if profile_name == "scale":
        return {
            "tracks": 36,
            "fish_base": 580,
            "fish_span": 126,
            "drift_pools": {"P07": (109, 0.30), "P08": (145, 0.13)},
        }
    if profile_name == "nodrift":
        return {
            "tracks": 12,
            "fish_base": 580,
            "fish_span": 126,
            "drift_pools": {},
        }
    if profile_name == "drift-suite":
        drift_pool = POOLS[1 + ((seed - 1) % 20)]
        start = 8 + ((seed - 1) % 5)
        return {
            "tracks": 4,
            "fish_base": 48,
            "fish_span": 8,
            "drift_pools": {drift_pool: (start, 0.70)},
            "baseline": 0.15,
            "drift_pool": drift_pool,
            "drift_start": start,
        }
    raise ValueError(profile_name)


def fish_id(slot_index: int, fish_index: int) -> str:
    del slot_index
    return f"F{fish_index:04d}"


def row_text(
    fish: str,
    pool: str,
    slot: str,
    segment: int,
    duration: int,
    displacement: int,
    speed: int,
    activity: int,
    valid_mask: int,
    padding: int,
    marker: str,
) -> str:
    return (
        f"{fish} {pool} {slot} {segment} {duration} {displacement} "
        f"{speed} {activity} {valid_mask} {padding} {marker}\n"
    )


def make_cell(
    profile_name: str,
    seed: int,
    config: dict,
    pool: str,
    slot: str,
) -> Tuple[List[str], CellTruth]:
    pool_index = int(pool[1:])
    slot_index = int(slot[1:])
    tracks = int(config["tracks"])
    fish_count = int(config["fish_base"]) + (
        (pool_index * 97 + slot_index * 53 + seed * 29) % int(config["fish_span"])
    )
    rng = stable_random(profile_name, seed, pool, slot)
    segment_start = (slot_index - 1) * tracks + 1
    base_ratio = 0.15 + 0.025 * (pool_index - 1)
    base_ratio += rng.uniform(-0.012, 0.012)
    base_ratio = min(0.82, max(0.05, base_ratio))
    drift_start = None
    drift_boost = 0.0
    if pool in config.get("drift_pools", {}):
        drift_start, drift_boost = config["drift_pools"][pool]
    if profile_name == "drift-suite":
        ratio = float(config["baseline"])
        if pool == config.get("drift_pool") and segment_start + tracks - 1 >= int(
            config["drift_start"]
        ):
            ratio = min(0.92, ratio + float(drift_boost))
    else:
        ratio = base_ratio
        if drift_start is not None and segment_start >= int(drift_start):
            ratio = min(0.92, ratio + float(drift_boost))

    normal_rows: List[str] = []
    truth = CellTruth(total_fish=fish_count)
    active_target = min(
        fish_count,
        max(0, int(round(fish_count * ratio))),
    )
    single_indices = {
        (pool_index * 11 + slot_index * 7 + seed + offset) % fish_count
        for offset in range(2 + ((pool_index + slot_index) % 3))
    }
    low_indices = {
        (pool_index * 17 + slot_index * 19 + seed + offset + 3) % fish_count
        for offset in range(2)
    }
    zero_indices = {
        (pool_index * 23 + slot_index * 13 + seed + offset + 7) % fish_count
        for offset in range(8 + ((pool_index * 3 + slot_index + seed) % 7))
    }
    if profile_name == "drift-suite":
        zero_indices = set()
        single_indices = set()
        low_indices = set()

    for fish_index in range(fish_count):
        fish = fish_id(slot_index, fish_index)
        track_count = 1 if fish_index in single_indices else tracks
        if profile_name == "drift-suite":
            active_segments = 0
            valid_segments = 0
            for track_index in range(track_count):
                segment = segment_start + track_index
                local_ratio = ratio
                if pool == config.get("drift_pool"):
                    if segment >= int(config["drift_start"]):
                        local_ratio = min(0.92, float(config["baseline"]) + float(drift_boost))
                    else:
                        local_ratio = float(config["baseline"])
                activity = 1 if rng.random() < local_ratio else 0
                pressure = 1.0 + rng.uniform(-0.08, 0.08)
                displacement = int(20 + 180 * pressure)
                speed = max(0, int(displacement / max(1, 0.10 * track_index + 0.08)))
                duration = int(90 + rng.randint(0, 70))
                normal_rows.append(
                    row_text(
                        fish,
                        pool,
                        slot,
                        segment,
                        duration,
                        displacement,
                        speed,
                        activity,
                        1,
                        0,
                        "1",
                    )
                )
                valid_segments += 1
                active_segments += activity
            if active_segments / valid_segments >= 0.30:
                truth.active_fish += 1
        else:
            is_active = fish_index < active_target
            if fish_index in zero_indices:
                is_active = False
            active_tracks = 0
            if not is_active and fish_index not in zero_indices:
                active_tracks = max(1, int(track_count * 0.20))
                if track_count == 1:
                    active_tracks = 0
            low_tracks = (
                set(rng.sample(range(track_count), active_tracks))
                if active_tracks > 0
                else set()
            )
            fish_active_segments = 0
            for track_index in range(track_count):
                segment = segment_start + track_index
                activity = 1 if track_index in low_tracks else 0
                if is_active:
                    activity = 1
                if fish_index in zero_indices:
                    activity = 0
                pressure = 1.0 + rng.uniform(-0.08, 0.08)
                displacement = int(20 + 180 * pressure)
                speed = max(0, int(displacement / max(1, 0.10 * track_index + 0.08)))
                duration = int(90 + rng.randint(0, 70))
                normal_rows.append(
                    row_text(
                        fish,
                        pool,
                        slot,
                        segment,
                        duration,
                        displacement,
                        speed,
                        activity,
                        1,
                        0,
                        "1",
                    )
                )
                fish_active_segments += activity
            if fish_active_segments == 0:
                truth.zero_active_fish += 1
            if track_count == 1:
                truth.single_segment_fish += 1
            if fish_active_segments / track_count >= 0.30:
                truth.active_fish += 1

    padding_count = 80 + ((pool_index * 5 + slot_index * 7 + seed) % 30)
    for index in range(padding_count):
        normal_rows.append(
            row_text(
                f"PAD{slot_index:02d}{index:04d}",
                pool,
                slot,
                segment_start + index,
                120,
                0,
                0,
                1,
                0,
                8,
                "1",
            )
        )

    if (pool, slot) in BAD_CELLS:
        bad_count = 26 + ((pool_index + slot_index * 3 + seed) % 14)
        truth.bad_segments = bad_count
        for index in range(bad_count):
            target_fish = fish_id(slot_index, index % fish_count)
            marker = ("NA", "9", "2")[index % 3]
            normal_rows.append(
                row_text(
                    target_fish,
                    pool,
                    slot,
                    900 + index,
                    120,
                    40,
                    1,
                    1,
                    1,
                    0,
                    marker,
                )
            )

    duplicate_count = max(1, len(normal_rows) // 250)
    for index in range(duplicate_count):
        normal_rows.append(normal_rows[(index * 37 + 11) % len(normal_rows)])

    rng.shuffle(normal_rows)
    truth.rows = len(normal_rows)
    return normal_rows, truth


def generate(profile_name: str, seed: int, out_dir: Path) -> None:
    config = profile(profile_name, seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    dimensions_path = out_dir / "dimensions.csv"
    with dimensions_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["pool_id", "slot_id"])
        for pool in POOLS:
            for slot in SLOTS:
                writer.writerow([pool, slot])

    ledger_path = out_dir / "ledger.txt"
    truth = {
        "profile": profile_name,
        "seed": seed,
        "pools": POOLS,
        "slots": SLOTS,
        "missing_cells": [list(cell) for cell in MISSING_CELLS],
        "inadmissible_cells": [list(cell) for cell in BAD_CELLS],
        "drift": {
            "pool": config.get("drift_pool", "P07" if profile_name in {"base", "scale"} else ""),
            "start_segment": config.get("drift_start", 37 if profile_name == "base" else 109 if profile_name == "scale" else -1),
            "any": bool(config.get("drift_pools")),
        },
        "cells": {},
        "rows": 0,
        "zero_active_fish": 0,
        "single_segment_fish": 0,
        "bad_segments": 0,
    }
    with ledger_path.open("w", encoding="utf-8") as stream:
        for pool in POOLS:
            for slot in SLOTS:
                if (pool, slot) in MISSING_CELLS:
                    truth["cells"][f"{pool}/{slot}"] = CellTruth().__dict__
                    continue
                rows, cell_truth = make_cell(profile_name, seed, config, pool, slot)
                for row in rows:
                    stream.write(row)
                truth["cells"][f"{pool}/{slot}"] = cell_truth.__dict__
                truth["rows"] += cell_truth.rows
                truth["zero_active_fish"] += cell_truth.zero_active_fish
                truth["single_segment_fish"] += cell_truth.single_segment_fish
                truth["bad_segments"] += cell_truth.bad_segments

    cells = aggregate_ledger(ledger_path)
    write_facts(cells, [(pool, slot) for pool in POOLS for slot in SLOTS], out_dir / "facts.csv")
    (out_dir / "truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--profile", choices=["base", "scale", "nodrift", "drift-suite"], default="base"
    )
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    generate(args.profile, args.seed, Path(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
