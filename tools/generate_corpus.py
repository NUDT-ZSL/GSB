#!/usr/bin/env python3
# Generate deterministic ESR1 embroidery corpora and matching config files.
# The generator contains no aggregation reference; verify_acceptance.py
# decodes the binary stream independently and recomputes all statistics.
from __future__ import annotations

import argparse
import json
import random
import struct
from pathlib import Path
from typing import Iterable

WIRE = struct.Struct("<iIIiiHHQ8s")
RECORD_SIZE = WIRE.size

STATIONS = [101, 102, 103, 104]
ACTIVE_STATIONS = [101, 102, 103]
COLORS = [1, 2, 3, 4, 5, 6]
BOUNDARY = {"x_min": -180_000, "x_max": 180_000, "y_min": -180_000, "y_max": 180_000}
SCALES = {0: 0.001, 1: 0.00125, 2: 0.0008}
DEFAULT_SCALE = 0.001


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_configs(directory: Path, stations: Iterable[int], colors: Iterable[int],
                  boundary: dict[str, int], scales: dict[int, float],
                  default_scale: float = DEFAULT_SCALE) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    write_text(directory / "stations.txt", "".join(f"{station}\n" for station in stations))
    write_text(directory / "colors.txt", "".join(f"{color}\n" for color in colors))
    boundary_text = "".join(f"{key}={value}\n" for key, value in boundary.items())
    write_text(directory / "boundary.properties", boundary_text)
    scale_lines = [f"default_mm_per_tick={default_scale:.10f}\n"]
    scale_lines.extend(
        f"scale.{code}={factor:.10f}\n" for code, factor in sorted(scales.items())
    )
    write_text(directory / "scales.properties", "".join(scale_lines))


def pack_record(record: tuple[int, int, int, int, int, int, int]) -> bytes:
    station, color, index, x, y, scale_code, timestamp = record
    return WIRE.pack(station, color, index, x, y, scale_code, 0, 0, b"\x00" * 8)


def write_records(path: Path,
                  records: list[tuple[int, int, int, int, int, int, int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as output:
        for record in records:
            output.write(pack_record(record))


def reflect(value: int, low: int, high: int) -> int:
    while value < low:
        value = 2 * low - value
    while value > high:
        value = 2 * high - value
    return max(low, min(high, value))


def scale_code_for(index_zero_based: int) -> int:
    if index_zero_based % 41 == 0:
        return 1
    if index_zero_based % 67 == 0:
        return 2
    return 0


def build_station(station: int, target_count: int, scale_multiplier: int,
                  seed: int) -> list[tuple[int, int, int, int, int, int, int]]:
    rng = random.Random(seed + station * 7919)
    records: list[tuple[int, int, int, int, int, int, int]] = []
    x = 0
    y = 0
    count = 0
    run_number = 0
    coordinate_limit = BOUNDARY["x_max"] - 10_000

    def append_stitch(color: int) -> None:
        nonlocal x, y, count
        dx = rng.randint(-1_300, 1_300)
        dy = rng.randint(-1_300, 1_300)
        x = reflect(x + dx, -coordinate_limit, coordinate_limit)
        y = reflect(y + dy, -coordinate_limit, coordinate_limit)
        if count % 997 == 0:
            x = BOUNDARY["x_max"]
        if count % 1_013 == 0:
            y = BOUNDARY["y_max"]
        records.append((station, color, count + 1, x, y,
                        scale_code_for(count),
                        1_765_000_000_000_000_000 + count * 1_000))
        count += 1

    while count < target_count:
        if run_number == 0:
            color = COLORS[0]
            run_length = min(target_count - count, 6_000 * scale_multiplier)
        elif run_number % 37 == 5:
            block_length = min(target_count - count, 1_200 * scale_multiplier)
            block_end = count + block_length
            while count < block_end:
                append_stitch(COLORS[count % len(COLORS)])
            run_number += 1
            continue
        elif run_number % 13 == 0:
            color = COLORS[run_number % len(COLORS)]
            run_length = min(target_count - count, 5_000 * scale_multiplier)
        else:
            color = COLORS[rng.randrange(len(COLORS))]
            run_length = min(target_count - count, rng.randint(24, 260))

        for _ in range(run_length):
            append_stitch(color)
        run_number += 1

    return records


def inject_out_of_bounds(
        records: list[tuple[int, int, int, int, int, int, int]],
        station: int, color: int, count: int, axis: str,
        start_offset: int) -> list[dict]:
    candidates = [index for index, record in enumerate(records)
                  if record[0] == station and record[1] == color]
    wanted = min(count, len(candidates))
    stride = max(1, len(candidates) // (count * 3))
    chosen = candidates[::stride][:wanted]
    injections = []
    for ordinal, position in enumerate(chosen):
        record = list(records[position])
        outside = start_offset + ordinal
        if axis == "x":
            record[3] = BOUNDARY["x_max"] + outside
        else:
            record[4] = BOUNDARY["y_min"] - outside
        records[position] = tuple(record)
        injections.append({"station_id": station, "color_segment_id": color,
                           "axis": axis, "offset_beyond_boundary": outside,
                           "record_index": record[2]})
    return injections


def make_main_dataset(root: Path, name: str, per_station: int, multiplier: int,
                      seed: int) -> dict:
    directory = root / name
    write_configs(directory, STATIONS, COLORS, BOUNDARY, SCALES)
    canonical: list[tuple[int, int, int, int, int, int, int]] = []
    for station in ACTIVE_STATIONS:
        canonical.extend(build_station(station, per_station, multiplier, seed))

    injections = []
    injections.extend(inject_out_of_bounds(canonical, 101, 3, 21, "x", 1))
    injections.extend(inject_out_of_bounds(canonical, 102, 5, 13, "y", 1))
    injections.extend(inject_out_of_bounds(canonical, 103, 1, 7, "x", 1))

    rows = list(canonical)
    for position in range(len(canonical)):
        if position % 17 == 0:
            rows.append(canonical[position])
    random.Random(seed + 991).shuffle(rows)
    write_records(directory / "records.bin", rows)

    manifest = {
        "dataset": name,
        "seed": seed,
        "record_size": RECORD_SIZE,
        "stations": STATIONS,
        "active_stations": ACTIVE_STATIONS,
        "zero_station": 104,
        "colors": COLORS,
        "boundary_raw_ticks": BOUNDARY,
        "scale_mm_per_raw_tick": {str(code): factor for code, factor in SCALES.items()},
        "default_scale_mm_per_raw_tick": DEFAULT_SCALE,
        "unique_canonical_records": len(canonical),
        "input_rows_with_duplicates": len(rows),
        "duplicate_rows": len(rows) - len(canonical),
        "scale_multiplier": multiplier,
        "out_of_bounds_injections": injections,
    }
    write_text(directory / "manifest.json",
               json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest


def make_edge_mixed(root: Path, seed: int) -> None:
    directory = root / "edge-mixed"
    boundary = {"x_min": -1_000, "x_max": 1_000, "y_min": -1_000, "y_max": 1_000}
    write_configs(directory, [1, 2, 3], [1, 2, 3], boundary, {0: 0.001})
    records: list[tuple[int, int, int, int, int, int, int]] = []
    index = 1
    for step in range(24):
        records.append((1, 1, index, step * 40, 0, 0, seed + index))
        index += 1
    for step in range(18):
        color = 2 if step % 2 == 0 else 3
        records.append((1, color, index, 500 + step * 5, 100 + step * 7, 0, seed + index))
        index += 1
    records.append((2, 1, 1, 1_000, -1_000, 0, seed + 1000))
    inject_out_of_bounds(records, 1, 2, 1, "x", 1)
    rows: list[tuple[int, int, int, int, int, int, int]] = []
    for record in records:
        rows.extend([record, record])
    random.Random(seed + 123).shuffle(rows)
    write_records(directory / "records.bin", rows)
    manifest = {
        "dataset": "edge-mixed",
        "record_size": RECORD_SIZE,
        "covers": ["zero_station_3", "single_stitch_station_2", "long_color_run",
                   "dense_color_switch", "duplicate_reports", "out_of_bounds"],
        "input_rows_with_duplicates": len(rows),
        "unique_records": len(records),
    }
    write_text(directory / "manifest.json",
               json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")


def make_edge_single(root: Path) -> None:
    directory = root / "edge-single"
    boundary = {"x_min": -10, "x_max": 10, "y_min": -10, "y_max": 10}
    write_configs(directory, [9], [9], boundary, {0: 0.001})
    write_records(directory / "records.bin", [(9, 9, 1, 0, 0, 0, 42)])
    write_text(directory / "manifest.json",
               json.dumps({"dataset": "edge-single", "covers": ["single_stitch_batch"]},
                          ensure_ascii=False, indent=2) + "\n")


def make_edge_boundary(root: Path) -> None:
    directory = root / "edge-boundary"
    boundary = {"x_min": -2_147_483_647, "x_max": 2_147_483_646,
                 "y_min": -2_147_483_648, "y_max": 2_147_483_647}
    write_configs(directory, [1], [1], boundary, {0: 0.000001})
    records = [
        (1, 1, 1, -2_147_483_648, -2_147_483_648, 0, 1),
        (1, 1, 2, 2_147_483_646, 2_147_483_647, 0, 2),
        (1, 1, 3, 2_147_483_647, 0, 0, 3),
        (1, 1, 4, -2_147_483_648, 0, 0, 4),
    ]
    write_records(directory / "records.bin", records)
    write_text(directory / "manifest.json",
               json.dumps({"dataset": "edge-boundary",
                           "covers": ["int32_extremes", "inclusive_boundary", "one_tick_outside"]},
                          ensure_ascii=False, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic embroidery ESR1 corpus")
    parser.add_argument("--root", type=Path, default=Path("artifacts/corpus"))
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--base-per-station", type=int, default=140_000)
    parser.add_argument("--large-multiplier", type=int, default=4)
    args = parser.parse_args()

    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    manifests = [
        make_main_dataset(root, "base", args.base_per_station, 1, args.seed),
        make_main_dataset(root, "large",
                          args.base_per_station * args.large_multiplier,
                          args.large_multiplier, args.seed),
    ]
    make_edge_mixed(root, args.seed)
    make_edge_single(root)
    make_edge_boundary(root)
    write_text(root / "generation-manifest.json",
               json.dumps({"seed": args.seed, "manifests": manifests},
                          ensure_ascii=False, indent=2) + "\n")
    for manifest in manifests:
        print(f"generated {manifest['dataset']}: {manifest['input_rows_with_duplicates']} rows "
              f"({manifest['unique_canonical_records']} unique) under {root / manifest['dataset']}")
    print(f"generated edge datasets under {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
