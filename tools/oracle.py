#!/usr/bin/env python3
"""Independent byte-level oracle for the ESR1 embroidery kernel.

This module intentionally uses only the Python standard library and does not
import the C++ implementation or the corpus generator's statistics.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

WIRE = struct.Struct("<iIIiiHHQ8s")
RECORD_SIZE = WIRE.size


def parse_id_list(path: str | Path) -> list[int]:
    ids: set[int] = set()
    text = Path(path).read_text(encoding="utf-8")
    stripped = text.strip()
    if stripped.startswith("[") or stripped.startswith("{"):
        for token in _integers(text):
            ids.add(int(token))
    else:
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue
            value = _first_integer(line)
            if value is not None:
                ids.add(value)
    return sorted(ids)


def _integers(text: str) -> list[int]:
    values: list[int] = []
    current = ""
    for char in text:
        if char.isdigit() or char in "+-":
            current += char
        else:
            if current and any(ch.isdigit() for ch in current):
                try:
                    values.append(int(current))
                except ValueError:
                    pass
            current = ""
    if current and any(ch.isdigit() for ch in current):
        try:
            values.append(int(current))
        except ValueError:
            pass
    return values


def _first_integer(line: str) -> int | None:
    value = ""
    for char in line:
        if char.isdigit() or (char in "+-" and not value):
            value += char
        elif value and any(ch.isdigit() for ch in value):
            break
    try:
        return int(value) if value and any(ch.isdigit() for ch in value) else None
    except ValueError:
        return None


def parse_boundary(path: str | Path) -> tuple[dict[str, int], dict[int, dict[str, int]]]:
    global_boundary = {"x_min": -(1 << 63), "x_max": (1 << 63) - 1,
                       "y_min": -(1 << 63), "y_max": (1 << 63) - 1}
    station_boundaries: dict[int, dict[str, int]] = {}
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//") or line.startswith("["):
            continue
        key, value_text = line.split("=", 1)
        key = key.strip().lower()
        value = int(value_text.strip())
        if key.startswith("station."):
            remainder = key[len("station."):]
            station_text, field = remainder.split(".", 1)
            station_boundaries.setdefault(int(station_text), dict(global_boundary))[field] = value
        elif key.startswith("boundary."):
            global_boundary[key[len("boundary."):]] = value
        else:
            global_boundary[key] = value
    return global_boundary, station_boundaries


def parse_scales(path: str | Path) -> tuple[float, dict[int, float]]:
    default_factor = 0.001
    scales: dict[int, float] = {}
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//") or line.startswith("["):
            continue
        if "=" in line:
            key, value_text = line.split("=", 1)
            key = key.strip().lower()
            factor = float(value_text.strip())
            if key in ("default_mm_per_tick", "default"):
                default_factor = factor
            elif key.startswith("scale."):
                scales[int(key.split(".", 1)[1])] = factor
            else:
                scales[int(key)] = factor
        else:
            code_text, factor_text = line.split()
            scales[int(code_text)] = float(factor_text)
    if default_factor <= 0:
        raise ValueError("default scale must be positive")
    return default_factor, scales


def load_config(directory: str | Path) -> dict[str, Any]:
    directory = Path(directory)
    boundary, station_boundaries = parse_boundary(directory / "boundary.properties")
    default_scale, scales = parse_scales(directory / "scales.properties")
    return {
        "stations": parse_id_list(directory / "stations.txt"),
        "colors": parse_id_list(directory / "colors.txt"),
        "boundary": boundary,
        "station_boundaries": station_boundaries,
        "default_scale": default_scale,
        "scales": scales,
    }


def decode_records(paths: list[str | Path]) -> list[dict[str, int]]:
    records: list[dict[str, int]] = []
    for path in paths:
        data = Path(path).read_bytes()
        if len(data) % RECORD_SIZE != 0:
            raise AssertionError(f"truncated ESR1 stream: {path}")
        for offset in range(0, len(data), RECORD_SIZE):
            (station, color, index, x, y, scale_code, flags,
             timestamp, _reserved) = WIRE.unpack_from(data, offset)
            records.append({
                "station": station, "color": color, "index": index,
                "x": x, "y": y, "scale": scale_code, "flags": flags,
                "timestamp": timestamp,
            })
    return records


class KahanSum:
    __slots__ = ("total", "correction")

    def __init__(self) -> None:
        self.total = 0.0
        self.correction = 0.0

    def add(self, value: float) -> None:
        adjusted = value - self.correction
        new_total = self.total + adjusted
        self.correction = (new_total - self.total) - adjusted
        self.total = new_total


def analyze(paths: list[str | Path], config: dict[str, Any],
            batch_id: str = "oracle-batch") -> dict[str, Any]:
    raw_records = decode_records(paths)
    input_count = len(raw_records)
    ordered = sorted(raw_records, key=lambda r: (
        r["station"], r["index"], r["color"], r["x"], r["y"],
        r["scale"], r["flags"], r["timestamp"]))

    unique: list[dict[str, int]] = []
    duplicate_count = 0
    for record in ordered:
        if unique and unique[-1]["station"] == record["station"] and unique[-1]["index"] == record["index"]:
            duplicate_count += 1
            continue
        unique.append(record)

    stations = config["stations"]
    colors = config["colors"]
    cells: dict[tuple[int, int], dict[str, Any]] = {}
    for station in stations:
        for color in colors:
            cells[(station, color)] = {
                "station_id": station,
                "color_segment_id": color,
                "stitch_count": 0,
                "out_of_bounds_count": 0,
                "color_segment_count": 0,
                "distance_gap_count": 0,
                "_distance_sum": KahanSum(),
                "average_stitch_distance_mm": None,
                "average_distance_status": "empty_unit",
                "blocked": False,
            }

    previous: dict[str, Any] | None = None
    previous_color: int | None = None
    previous_station: int | None = None
    total_oob = 0
    total_segments = 0

    for stitch in unique:
        key = (stitch["station"], stitch["color"])
        if key not in cells:
            raise AssertionError(f"unlisted identifier in oracle: {key}")
        cell = cells[key]
        cell["stitch_count"] += 1

        boundary = config["station_boundaries"].get(stitch["station"], config["boundary"])
        outside = not (boundary["x_min"] <= stitch["x"] <= boundary["x_max"] and
                       boundary["y_min"] <= stitch["y"] <= boundary["y_max"])
        if outside:
            cell["out_of_bounds_count"] += 1
            cell["blocked"] = True
            total_oob += 1

        if previous_station != stitch["station"]:
            previous_color = None
        if previous_color != stitch["color"]:
            cell["color_segment_count"] += 1
            total_segments += 1
            previous_color = stitch["color"]

        if previous is not None and previous["station"] == stitch["station"] and \
                previous["color"] == stitch["color"]:
            factor = config["scales"].get(stitch["scale"], config["default_scale"])
            distance = math.hypot(stitch["x"] - previous["x"],
                                  stitch["y"] - previous["y"]) * factor
            cell["_distance_sum"].add(distance)
            cell["distance_gap_count"] += 1

        previous = stitch
        previous_station = stitch["station"]

    cell_list: list[dict[str, Any]] = []
    return_units: list[dict[str, Any]] = []
    nonempty = 0
    for station in stations:
        for color in colors:
            cell = cells[(station, color)]
            gap_count = cell["distance_gap_count"]
            if gap_count:
                average = cell["_distance_sum"].total / gap_count
                status = "same_color_adjacent_gaps"
            elif cell["stitch_count"]:
                average = None
                status = "single_point_runs_without_internal_gap"
            else:
                average = None
                status = "empty_unit"
            cell["average_stitch_distance_mm"] = average
            cell["average_distance_status"] = status
            if cell["stitch_count"]:
                nonempty += 1
            public_cell = {key: value for key, value in cell.items() if not key.startswith("_")}
            cell_list.append(public_cell)
            if cell["out_of_bounds_count"]:
                return_units.append({
                    "station_id": station,
                    "color_segment_id": color,
                    "stitch_count": cell["stitch_count"],
                    "out_of_bounds_count": cell["out_of_bounds_count"],
                    "color_segment_count": cell["color_segment_count"],
                    "distance_gap_count": gap_count,
                    "average_stitch_distance_mm": average,
                    "average_distance_status": status,
                })

    verdict = {
        "decision_code": "RETURN_REQUIRED" if return_units else "SENDABLE",
        "decision": "return_for_reexport" if return_units else "can_send_to_machine",
        "send_to_machine": not return_units,
        "reason_codes": ["OUT_OF_BOUNDS"] if return_units else [],
        "return_scope": return_units,
    }
    return {
        "schema": "embroidery-reference/v1",
        "batch_id": batch_id,
        "record_size": RECORD_SIZE,
        "totals": {
            "input_records": input_count,
            "unique_stitches": len(unique),
            "duplicate_records_removed": duplicate_count,
            "legal_units": len(cell_list),
            "nonempty_units": nonempty,
            "empty_units_retained": len(cell_list) - nonempty,
            "out_of_bounds_stitches": total_oob,
            "color_continuous_segments": total_segments,
        },
        "verdict": verdict,
        "units": cell_list,
    }


def write_reference(reference: dict[str, Any], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reference, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Compute independent ESR1 reference statistics")
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--records", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    record_paths = args.records or [args.dataset / "records.bin"]
    reference = analyze([str(path) for path in record_paths], load_config(args.dataset))
    write_reference(reference, args.out)
    print(json.dumps({"out": str(args.out), "totals": reference["totals"],
                      "verdict": reference["verdict"]["decision_code"]}, ensure_ascii=False))
