#!/usr/bin/env python3
"""Deterministic local waste-collection corpus generator.

The generator intentionally emits integer-grid geometry.  Boundary equality is
therefore exact and the independent Python reference can use the same integer
coordinates without epsilon comparisons.
"""

from __future__ import annotations

import argparse
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


WORLD = 8192
GRID_COLS = 32
GRID_ROWS = 16
CELL_W = WORLD // GRID_COLS
CELL_H = WORLD // GRID_ROWS
REGION_ROWS = 2


class SplitMix64:
    def __init__(self, seed: int) -> None:
        self.state = seed & ((1 << 64) - 1)

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & ((1 << 64) - 1)
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & ((1 << 64) - 1)
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & ((1 << 64) - 1)
        return z ^ (z >> 31)

    def randint(self, low: int, high: int) -> int:
        if high < low:
            raise ValueError((low, high))
        return low + self.next_u64() % (high - low + 1)


@dataclass(frozen=True)
class HoleInfo:
    area_id: str
    hole_id: str
    x0: int
    y0: int
    x1: int
    y1: int


@dataclass
class AreaInfo:
    area_id: str
    region_id: str
    col: int
    row: int
    x0: int
    y0: int
    x1: int
    y1: int
    hole: HoleInfo | None = None


def _ring_rectangle(x0: int, y0: int, x1: int, y1: int, reverse: bool = False) -> list[list[int]]:
    ring = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    if reverse:
        ring.reverse()
    return ring


def build_grid_geometry(seed: int) -> tuple[dict[str, Any], list[AreaInfo]]:
    regions = [
        {"region_id": f"R{band:02d}", "name": f"服务区域{band:02d}"}
        for band in range(GRID_ROWS // REGION_ROWS)
    ]
    areas: list[dict[str, Any]] = []
    area_infos: list[AreaInfo] = []
    for row in range(GRID_ROWS):
        for col in range(GRID_COLS):
            linear = row * GRID_COLS + col
            area_id = f"A{linear:05d}"
            region_id = f"R{row // REGION_ROWS:02d}"
            x0, x1 = col * CELL_W, (col + 1) * CELL_W
            y0, y1 = row * CELL_H, (row + 1) * CELL_H
            holes: list[dict[str, Any]] = []
            hole_info: HoleInfo | None = None
            if (col * 7 + row * 11 + seed % 7) % 37 == 0:
                hx0, hy0 = x0 + 48, y0 + 96
                hx1, hy1 = x1 - 48, y1 - 96
                hole_id = f"H{linear:05d}"
                holes.append(
                    {
                        "hole_id": hole_id,
                        "ring": _ring_rectangle(hx0, hy0, hx1, hy1, reverse=(linear % 2 == 0)),
                    }
                )
                hole_info = HoleInfo(area_id, hole_id, hx0, hy0, hx1, hy1)
            areas.append(
                {
                    "area_id": area_id,
                    "region_id": region_id,
                    "outer": _ring_rectangle(x0, y0, x1, y1, reverse=(linear % 2 == 1)),
                    "holes": holes,
                }
            )
            area_infos.append(AreaInfo(area_id, region_id, col, row, x0, y0, x1, y1, hole_info))
    geometry = {
        "schema": "waste-geometry-v1",
        "coordinate_system": "local_integer_grid",
        "coordinate_unit": "grid_unit",
        "min_x": 0,
        "min_y": 0,
        "max_x": WORLD,
        "max_y": WORLD,
        "regions": regions,
        "areas": areas,
    }
    return geometry, area_infos


def _geometry_info_for(area: AreaInfo) -> dict[str, Any]:
    holes = []
    if area.hole is not None:
        hole = area.hole
        holes.append(
            {
                "hole_id": hole.hole_id,
                "ring": _ring_rectangle(hole.x0, hole.y0, hole.x1, hole.y1),
            }
        )
    return {
        "area_id": area.area_id,
        "region_id": area.region_id,
        "outer": _ring_rectangle(area.x0, area.y0, area.x1, area.y1),
        "holes": holes,
    }


def build_edge_geometry(profile: str) -> tuple[dict[str, Any], list[AreaInfo]]:
    if profile == "triangle":
        geometry = {
            "schema": "waste-geometry-v1",
            "coordinate_system": "local_integer_grid",
            "min_x": 0,
            "min_y": 0,
            "max_x": 1000,
            "max_y": 1000,
            "regions": [
                {"region_id": "R00", "name": "三角区域"},
                {"region_id": "R01", "name": "相邻三角区域"},
            ],
            "areas": [
                {
                    "area_id": "A00000",
                    "region_id": "R00",
                    "outer": [[0, 0], [1000, 0], [500, 1000]],
                    "holes": [],
                },
                {
                    "area_id": "A00001",
                    "region_id": "R01",
                    "outer": [[500, 1000], [1000, 0], [1000, 1000]],
                    "holes": [],
                },
            ],
        }
        infos = [
            AreaInfo("A00000", "R00", 0, 0, 0, 0, 500, 1000),
            AreaInfo("A00001", "R01", 1, 0, 500, 0, 1000, 1000),
        ]
        return geometry, infos

    if profile == "nearhole":
        geometry = {
            "schema": "waste-geometry-v1",
            "coordinate_system": "local_integer_grid",
            "min_x": 0,
            "min_y": 0,
            "max_x": 1200,
            "max_y": 1000,
            "regions": [
                {"region_id": "R00", "name": "近满内洞区域"},
                {"region_id": "R01", "name": "右侧相邻区域"},
            ],
            "areas": [
                {
                    "area_id": "A00000",
                    "region_id": "R00",
                    "outer": [[0, 0], [1000, 0], [1000, 1000], [0, 1000]],
                    "holes": [
                        {
                            "hole_id": "H00000",
                            "ring": [[1, 1], [999, 1], [999, 999], [1, 999]],
                        }
                    ],
                },
                {
                    "area_id": "A00001",
                    "region_id": "R01",
                    "outer": [[1000, 0], [1200, 0], [1200, 1000], [1000, 1000]],
                    "holes": [],
                },
            ],
        }
        infos = [
            AreaInfo("A00000", "R00", 0, 0, 0, 0, 1000, 1000, HoleInfo("A00000", "H00000", 1, 1, 999, 999)),
            AreaInfo("A00001", "R01", 1, 0, 1000, 0, 1200, 1000),
        ]
        return geometry, infos

    raise ValueError(f"no edge geometry for profile {profile}")


def _event(
    profile: str,
    index: int,
    container_id: str,
    shift_id: str,
    x: int,
    y: int,
    weight: int,
) -> dict[str, Any]:
    return {
        "event_id": f"E{profile.upper():0<6}{index:09d}"[:24],
        "container_id": container_id,
        "shift_id": shift_id,
        "x": x,
        "y": y,
        "net_weight_g": weight,
    }


def _shared_edge_point(rng: SplitMix64) -> tuple[int, int]:
    if rng.next_u64() % 2 == 0:
        col = rng.randint(1, GRID_COLS - 1)
        row = rng.randint(0, GRID_ROWS - 1)
        return col * CELL_W, row * CELL_H + rng.randint(24, CELL_H - 24)
    row = rng.randint(1, GRID_ROWS - 1)
    col = rng.randint(0, GRID_COLS - 1)
    return col * CELL_W + rng.randint(24, CELL_W - 24), row * CELL_H


def _shared_vertex_point(rng: SplitMix64) -> tuple[int, int]:
    col = rng.randint(1, GRID_COLS - 1)
    row = rng.randint(1, GRID_ROWS - 1)
    return col * CELL_W, row * CELL_H


def _hole_boundary_point(rng: SplitMix64, hole_areas: list[AreaInfo]) -> tuple[int, int]:
    area = hole_areas[rng.randint(0, len(hole_areas) - 1)]
    assert area.hole is not None
    h = area.hole
    side = rng.randint(0, 3)
    if side == 0:
        return h.x0, rng.randint(h.y0 + 2, h.y1 - 2)
    if side == 1:
        return h.x1, rng.randint(h.y0 + 2, h.y1 - 2)
    if side == 2:
        return rng.randint(h.x0 + 2, h.x1 - 2), h.y0
    return rng.randint(h.x0 + 2, h.x1 - 2), h.y1


def _hole_vertex_point(rng: SplitMix64, hole_areas: list[AreaInfo]) -> tuple[int, int]:
    area = hole_areas[rng.randint(0, len(hole_areas) - 1)]
    assert area.hole is not None
    h = area.hole
    return (h.x0, h.y0) if rng.next_u64() % 2 else (h.x1, h.y1)


def _outer_world_point(rng: SplitMix64) -> tuple[int, int]:
    side = rng.randint(0, 3)
    if side == 0:
        return rng.randint(1, CELL_W - 2), 0
    if side == 1:
        return WORLD - rng.randint(1, CELL_W - 2), WORLD
    if side == 2:
        return 0, rng.randint(1, CELL_H - 2)
    return WORLD, WORLD - rng.randint(1, CELL_H - 2)


def _boundary_point(rng: SplitMix64, hole_areas: list[AreaInfo]) -> tuple[int, int]:
    kind = rng.next_u64() % 100
    if kind < 66:
        return _shared_edge_point(rng)
    if kind < 80:
        return _shared_vertex_point(rng)
    if hole_areas and kind < 96:
        return _hole_boundary_point(rng, hole_areas)
    if hole_areas and kind < 99:
        return _hole_vertex_point(rng, hole_areas)
    return _outer_world_point(rng)


def _inside_point(rng: SplitMix64, area_infos: list[AreaInfo]) -> tuple[int, int]:
    for _ in range(20):
        area = area_infos[rng.randint(0, len(area_infos) - 1)]
        x = rng.randint(area.x0 + 2, area.x1 - 2)
        y = rng.randint(area.y0 + 2, area.y1 - 2)
        if area.hole is not None:
            h = area.hole
            if h.x0 <= x <= h.x1 and h.y0 <= y <= h.y1:
                continue
        return x, y
    raise RuntimeError("could not place interior point")


def _hole_interior_point(rng: SplitMix64, hole_areas: list[AreaInfo]) -> tuple[int, int]:
    area = hole_areas[rng.randint(0, len(hole_areas) - 1)]
    assert area.hole is not None
    h = area.hole
    return rng.randint(h.x0 + 2, h.x1 - 2), rng.randint(h.y0 + 2, h.y1 - 2)


def _outside_point(rng: SplitMix64) -> tuple[int, int]:
    if rng.next_u64() % 2 == 0:
        return rng.randint(-80, -2), rng.randint(-80, WORLD + 80)
    return rng.randint(WORLD + 2, WORLD + 80), rng.randint(-80, WORLD + 80)


def generate_events(
    profile: str,
    seed: int,
    event_count: int,
    boundary_ratio: float,
    area_infos: list[AreaInfo] | None = None,
) -> list[dict[str, Any]]:
    rng = SplitMix64(seed)
    events: list[dict[str, Any]] = []

    if profile == "empty":
        return events
    if profile == "triangle":
        if event_count <= 0:
            return []
        fixtures = [
            (0, 0),
            (1000, 0),
            (500, 1000),
            (500, 500),
            (250, 500),
            (750, 500),
            (600, 800),
            (500, 1000),
            (999, 999),
            (-10, 500),
            (500, -10),
            (500, 1000),
        ]
        for i in range(event_count):
            x, y = fixtures[i % len(fixtures)]
            events.append(
                _event(profile, i, f"C{i // 4:07d}", f"S{i % 6:02d}", x, y, 1000 + i * 37 % 500000)
            )
        return events
    if profile == "nearhole":
        if event_count <= 0:
            return []
        fixtures = [
            (500, 500),
            (2, 500),
            (998, 500),
            (500, 2),
            (500, 998),
            (1, 1),
            (999, 999),
            (1000, 500),
            (100, 100),
            (1100, 500),
            (0, 0),
            (1000, 1000),
        ]
        for i in range(event_count):
            x, y = fixtures[i % len(fixtures)]
            events.append(
                _event(profile, i, f"C{i // 4:07d}", f"S{i % 6:02d}", x, y, 1000 + i * 41 % 500000)
            )
        return events
    if profile == "single":
        return [_event(profile, 0, "C0000000", "S00", 5 * CELL_W + 33, 3 * CELL_H + 55, 123456)]
    if profile == "samepoint":
        x, y = 8 * CELL_W + 41, 6 * CELL_H + 63
        for i in range(event_count):
            events.append(_event(profile, i, "C-SAME-POS", f"S{i % 6:02d}", x, y, 12000))
        return events

    if area_infos is None:
        raise ValueError("area_infos required for profile " + profile)
    hole_areas = [area for area in area_infos if area.hole is not None]
    target_boundary = int(round(event_count * boundary_ratio))
    next_container = 0
    while len(events) < event_count:
        index = len(events)
        if index < target_boundary:
            x, y = _boundary_point(rng, hole_areas)
        else:
            bucket = rng.next_u64() % 100
            if hole_areas and bucket < 4:
                x, y = _hole_interior_point(rng, hole_areas)
            elif bucket < 6:
                x, y = _outside_point(rng)
            else:
                x, y = _inside_point(rng, area_infos)
        weight = rng.randint(1000, 500000)
        container_id = f"C{next_container:07d}"
        shift_id = f"S{rng.randint(0, 5):02d}"
        event = _event(profile, index, container_id, shift_id, x, y, weight)
        events.append(event)
        next_container += 1
        if len(events) < event_count and index < target_boundary and rng.next_u64() % 100 < 3:
            clone = dict(event)
            clone["event_id"] = f"E{profile.upper():0<6}{len(events):09d}"[:24]
            clone["shift_id"] = f"S{(int(event['shift_id'][1:]) + 3) % 6:02d}"
            events.append(clone)
    return events[:event_count]


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
        handle.write("\n")


def write_events(root: Path, events: list[dict[str, Any]], batch_size: int, profile: str) -> dict[str, Any]:
    batch_dir = root / "batches"
    batch_dir.mkdir(parents=True, exist_ok=True)
    batches = []
    if events:
        actual_batch = max(1, batch_size)
        for start in range(0, len(events), actual_batch):
            batch_id = f"B{start // actual_batch:05d}"
            rel = f"batches/{batch_id}.jsonl"
            path = root / rel
            chunk = events[start : start + actual_batch]
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                for event in chunk:
                    handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
                    handle.write("\n")
            batches.append({"batch_id": batch_id, "path": rel, "event_count": len(chunk)})
    else:
        # Keep the empty profile runnable as a manifest with one explicit empty batch.
        rel = "batches/B00000.jsonl"
        path = root / rel
        path.write_text("", encoding="utf-8")
        batches.append({"batch_id": "B00000", "path": rel, "event_count": 0})
    return {
        "schema": "waste-manifest-v1",
        "profile": profile,
        "geometry": "geometry.json",
        "batch_size": max(1, batch_size),
        "event_count": len(events),
        "batches": batches,
    }


def generate(root: Path, profile: str, seed: int, event_count: int, batch_size: int, boundary_ratio: float) -> dict[str, Any]:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    if profile in {"triangle", "nearhole"}:
        geometry, infos = build_edge_geometry(profile)
    else:
        geometry, infos = build_grid_geometry(seed)
    events = generate_events(profile, seed, event_count, boundary_ratio, infos)
    write_json(root / "geometry.json", geometry)
    manifest = write_events(root, events, batch_size, profile)
    config = {
        "schema": "waste-corpus-config-v1",
        "profile": profile,
        "seed": seed,
        "event_count": event_count,
        "batch_size": batch_size,
        "boundary_target_ratio": boundary_ratio,
        "regions": len(geometry["regions"]),
        "areas": len(geometry["areas"]),
        "coordinate_system": "int64_integer_grid",
        "ownership_rules": {
            "interior": "strictly inside outer ring, outside all holes",
            "boundary": "collect all containing ring boundaries, sort area_id, choose least",
            "hole_interior": "unassigned inside_hole",
            "outside": "unassigned outside_all",
        },
    }
    write_json(root / "config.json", config)
    write_json(root / "manifest.json", manifest)
    return {"root": str(root), **config, "batches": len(manifest["batches"])}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--profile", default="base")
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--events", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=2000)
    parser.add_argument("--boundary-ratio", type=float, default=None)
    args = parser.parse_args()

    defaults = {
        "base": (32000, 0.06),
        "boundary25": (32000, 0.31),
        "scale4x": (128000, 0.06),
        "empty": (0, 0.0),
        "single": (1, 0.0),
        "samepoint": (240, 0.0),
        "triangle": (120, 0.60),
        "nearhole": (240, 0.45),
    }
    event_count, boundary_ratio = defaults[args.profile]
    if args.events is not None:
        event_count = args.events
    if args.boundary_ratio is not None:
        boundary_ratio = args.boundary_ratio
    summary = generate(
        Path(args.out),
        args.profile,
        args.seed,
        event_count,
        args.batch_size,
        boundary_ratio,
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
