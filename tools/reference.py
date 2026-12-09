#!/usr/bin/env python3
"""Independent integer-geometry reference for the waste assignment corpus.

This implementation never calls or links the C++ kernel.  It uses a winding
number test, integer cross products, and an explicit candidate-list tie-break.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


@dataclass
class Area:
    area_id: str
    region_id: str
    outer: list[tuple[int, int]]
    holes: list[tuple[str, list[tuple[int, int]]]]
    bbox: tuple[int, int, int, int]


def _point(value: list[int]) -> tuple[int, int]:
    return int(value[0]), int(value[1])


def _ring(value: list[list[int]]) -> list[tuple[int, int]]:
    ring = [_point(item) for item in value]
    if len(ring) < 3:
        raise ValueError("ring needs at least three vertices")
    return ring


def load_geometry(path: Path) -> tuple[dict[str, Any], list[Area]]:
    root = json.loads(path.read_text(encoding="utf-8"))
    areas: list[Area] = []
    for raw in root["areas"]:
        outer = _ring(raw["outer"])
        holes: list[tuple[str, list[tuple[int, int]]]] = []
        for number, hole in enumerate(raw.get("holes", [])):
            if isinstance(hole, list):
                hole_id, ring_raw = f"H{number}", hole
            else:
                hole_id, ring_raw = hole.get("hole_id", f"H{number}"), hole["ring"]
            holes.append((hole_id, _ring(ring_raw)))
        xs = [x for x, _ in outer]
        ys = [y for _, y in outer]
        areas.append(
            Area(
                raw["area_id"],
                raw["region_id"],
                outer,
                holes,
                (min(xs), min(ys), max(xs), max(ys)),
            )
        )
    areas.sort(key=lambda area: area.area_id)
    return root, areas


def orientation(a: tuple[int, int], b: tuple[int, int], p: tuple[int, int]) -> int:
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def on_segment(a: tuple[int, int], b: tuple[int, int], p: tuple[int, int]) -> bool:
    if orientation(a, b, p) != 0:
        return False
    return min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def classify_ring(ring: list[tuple[int, int]], p: tuple[int, int]) -> tuple[str, str]:
    for vertex in ring:
        if vertex == p:
            return "vertex", "vertex"
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        if on_segment(a, b, p):
            return "boundary", f"edge:{i}"
    winding = 0
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        if a[1] <= p[1]:
            if b[1] > p[1] and orientation(a, b, p) > 0:
                winding += 1
        elif b[1] <= p[1] and orientation(a, b, p) < 0:
            winding -= 1
    return ("inside", "") if winding != 0 else ("outside", "")


def _bbox_contains(area: Area, p: tuple[int, int]) -> bool:
    x0, y0, x1, y1 = area.bbox
    return x0 <= p[0] <= x1 and y0 <= p[1] <= y1


def assign(areas: list[Area], p: tuple[int, int]) -> dict[str, Any]:
    interiors: list[str] = []
    boundaries: list[tuple[str, str, bool, str]] = []
    excluded_holes: list[str] = []
    for area in areas:
        if not _bbox_contains(area, p):
            continue
        outer_kind, _ = classify_ring(area.outer, p)
        if outer_kind == "outside":
            continue
        if outer_kind in {"boundary", "vertex"}:
            boundaries.append((area.area_id, "", outer_kind == "vertex", ""))
            continue
        stopped = False
        for hole_id, ring in area.holes:
            hole_kind, _ = classify_ring(ring, p)
            if hole_kind in {"boundary", "vertex"}:
                boundaries.append((area.area_id, hole_id, hole_kind == "vertex", hole_id))
                stopped = True
                break
            if hole_kind == "inside":
                excluded_holes.append(hole_id)
                stopped = True
                break
        if not stopped:
            interiors.append(area.area_id)

    if boundaries:
        boundaries.sort(key=lambda item: item[0])
        area_id, hole_id, is_vertex, _ = boundaries[0]
        candidates = sorted({item[0] for item in boundaries})
        region_id = next(area.region_id for area in areas if area.area_id == area_id)
        if len(boundaries) > 1:
            category = "boundary_shared_vertex" if is_vertex else "boundary_shared_edge"
            kind = "shared_vertex" if is_vertex else "shared_edge"
            detail = (
                "point on a shared "
                + ("vertex" if is_vertex else "edge")
                + f"; selected least area_id among {len(boundaries)} candidates"
            )
        elif hole_id:
            category = "boundary_hole_vertex" if is_vertex else "boundary_hole_edge"
            kind = "hole_vertex" if is_vertex else "hole_edge"
            detail = f"point on hole {hole_id} boundary; assigned to its owning service area"
        else:
            category = "boundary_outer_vertex" if is_vertex else "boundary_outer_edge"
            kind = "outer_vertex" if is_vertex else "outer_edge"
            detail = "point on the sole area's outer boundary"
        return {
            "assigned": True,
            "region_id": region_id,
            "area_id": area_id,
            "evidence_category": category,
            "boundary_flag": True,
            "boundary_kind": kind,
            "boundary_rule": "min_area_id" if len(boundaries) > 1 else "sole_boundary_candidate",
            "boundary_candidates": candidates,
            "hole_id": hole_id,
            "detail": detail,
        }

    if interiors:
        interiors.sort()
        area_id = interiors[0]
        region_id = next(area.region_id for area in areas if area.area_id == area_id)
        if len(interiors) == 1:
            return {
                "assigned": True,
                "region_id": region_id,
                "area_id": area_id,
                "evidence_category": "interior",
                "boundary_flag": False,
                "boundary_kind": "none",
                "boundary_rule": "none",
                "boundary_candidates": [area_id],
                "hole_id": "",
                "detail": "point strictly inside outer ring and outside all holes",
            }
        return {
            "assigned": True,
            "region_id": region_id,
            "area_id": area_id,
            "evidence_category": "overlap",
            "boundary_flag": True,
            "boundary_kind": "overlap",
            "boundary_rule": "min_area_id",
            "boundary_candidates": sorted(interiors),
            "hole_id": "",
            "detail": "point inside multiple service areas; selected least area_id",
        }

    if excluded_holes:
        hole_id = sorted(excluded_holes)[0]
        return {
            "assigned": False,
            "region_id": "",
            "area_id": "",
            "evidence_category": "inside_hole",
            "boundary_flag": False,
            "boundary_kind": "hole_interior",
            "boundary_rule": "none",
            "boundary_candidates": [],
            "hole_id": hole_id,
            "detail": f"point is inside excluded hole {hole_id}; not counted for its host area",
        }

    return {
        "assigned": False,
        "region_id": "",
        "area_id": "",
        "evidence_category": "outside_all",
        "boundary_flag": False,
        "boundary_kind": "outside",
        "boundary_rule": "none",
        "boundary_candidates": [],
        "hole_id": "",
        "detail": "point is outside every service area",
    }


def iter_events(manifest_path: Path) -> Iterable[dict[str, Any]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = manifest_path.parent
    for batch in manifest["batches"]:
        path = base / batch["path"]
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    yield json.loads(line)


def _fnv_update(hash_value: int, text: str) -> int:
    for byte in text.encode("utf-8"):
        hash_value ^= byte
        hash_value = (hash_value * 0x100000001B3) & ((1 << 64) - 1)
    hash_value ^= 0x1F
    hash_value = (hash_value * 0x100000001B3) & ((1 << 64) - 1)
    return hash_value


def geometry_fingerprint(geometry: dict[str, Any]) -> str:
    regions = sorted(geometry.get("regions", []), key=lambda item: item["region_id"])
    areas = sorted(geometry.get("areas", []), key=lambda item: item["area_id"])
    min_x = geometry.get("min_x", 0)
    min_y = geometry.get("min_y", 0)
    max_x = geometry.get("max_x", 0)
    max_y = geometry.get("max_y", 0)
    h = 0xCBF29CE484222325
    h = _fnv_update(h, f"waste-geometry-v1|{min_x},{min_y},{max_x},{max_y}|")
    for region in regions:
        h = _fnv_update(h, f"R|{region['region_id']}|{region.get('name', region['region_id'])}|")
    for area in areas:
        points = "".join(f";{int(p[0])},{int(p[1])}" for p in area["outer"])
        h = _fnv_update(h, f"A|{area['area_id']}|{area['region_id']}|O{points}|")
        for number, hole in enumerate(area.get("holes", [])):
            if isinstance(hole, list):
                hole_id, ring = f"H{number}", hole
            else:
                hole_id, ring = hole.get("hole_id", f"H{number}"), hole["ring"]
            points = "".join(f";{int(p[0])},{int(p[1])}" for p in ring)
            h = _fnv_update(h, f"H|{hole_id}|{points}|")
    return f"{h:016x}"


def build_reference(manifest_path: Path, output_dir: Path) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = manifest_path.parent
    geometry_path = base / manifest["geometry"]
    geometry = json.loads(geometry_path.read_text(encoding="utf-8"))
    areas = load_geometry(geometry_path)[1]
    fingerprint = geometry_fingerprint(geometry)
    regions = sorted(geometry.get("regions", []), key=lambda item: item["region_id"])
    area_order = [area.area_id for area in areas]
    area_region = {area.area_id: area.region_id for area in areas}
    stats = {
        area.area_id: {"service_count": 0, "net_weight_g": 0}
        for area in areas
    }
    region_stats = {
        region["region_id"]: {"service_count": 0, "net_weight_g": 0}
        for region in regions
    }
    reasons: dict[str, dict[str, int]] = {}
    total_count = 0
    total_weight = 0
    assigned_count = 0
    assigned_weight = 0
    unassigned_count = 0
    unassigned_weight = 0
    output_dir.mkdir(parents=True, exist_ok=True)

    with (output_dir / "decisions.jsonl").open("w", encoding="utf-8", newline="\n") as decisions, (
        output_dir / "evidence.jsonl"
    ).open("w", encoding="utf-8", newline="\n") as evidence:
        for event in iter_events(manifest_path):
            point = (int(event["x"]), int(event["y"]))
            result = assign(areas, point)
            weight = int(event["net_weight_g"])
            total_count += 1
            total_weight += weight
            decision = {
                "event_id": event["event_id"],
                "container_id": event.get("container_id", ""),
                "shift_id": event.get("shift_id", ""),
                "x": point[0],
                "y": point[1],
                "net_weight_g": weight,
                "assigned": result["assigned"],
                "region_id": result["region_id"],
                "area_id": result["area_id"],
                "evidence_category": result["evidence_category"],
                "boundary_flag": result["boundary_flag"],
                "boundary_kind": result["boundary_kind"],
                "boundary_rule": result["boundary_rule"],
                "boundary_candidates": result["boundary_candidates"],
                "hole_id": result["hole_id"],
                "geometry_fingerprint": fingerprint,
            }
            evidence_row = {
                "event_id": event["event_id"],
                "decision_id": event["event_id"],
                "region_id": result["region_id"],
                "area_id": result["area_id"],
                "evidence_category": result["evidence_category"],
                "boundary_flag": result["boundary_flag"],
                "boundary_kind": result["boundary_kind"],
                "boundary_rule": result["boundary_rule"],
                "boundary_candidates": result["boundary_candidates"],
                "hole_id": result["hole_id"],
                "detail": result["detail"],
                "geometry_fingerprint": fingerprint,
            }
            decisions.write(json.dumps(decision, ensure_ascii=False, separators=(",", ":")) + "\n")
            evidence.write(json.dumps(evidence_row, ensure_ascii=False, separators=(",", ":")) + "\n")
            if result["assigned"]:
                assigned_count += 1
                assigned_weight += weight
                area_id = result["area_id"]
                region_id = result["region_id"]
                stats[area_id]["service_count"] += 1
                stats[area_id]["net_weight_g"] += weight
                region_stats[region_id]["service_count"] += 1
                region_stats[region_id]["net_weight_g"] += weight
            else:
                unassigned_count += 1
                unassigned_weight += weight
                reason = reasons.setdefault(
                    result["evidence_category"], {"event_count": 0, "net_weight_g": 0}
                )
                reason["event_count"] += 1
                reason["net_weight_g"] += weight

    totals = {
        "event_count": total_count,
        "net_weight_g": total_weight,
        "assigned_event_count": assigned_count,
        "assigned_net_weight_g": assigned_weight,
        "unassigned_event_count": unassigned_count,
        "unassigned_net_weight_g": unassigned_weight,
    }
    region_rows = []
    for region in regions:
        region_id = region["region_id"]
        region_area_rows = [
            {
                "area_id": area_id,
                "service_count": stats[area_id]["service_count"],
                "net_weight_g": stats[area_id]["net_weight_g"],
            }
            for area_id in area_order
            if area_region[area_id] == region_id
        ]
        region_rows.append(
            {
                "region_id": region_id,
                "name": region.get("name", region_id),
                "service_count": region_stats[region_id]["service_count"],
                "net_weight_g": region_stats[region_id]["net_weight_g"],
                "areas": region_area_rows,
            }
        )
    region_summary = {
        "schema": "waste-region-summary-v1",
        "geometry_fingerprint": fingerprint,
        "regions": region_rows,
        "totals": totals,
    }
    area_summary = {
        "schema": "waste-area-summary-v1",
        "geometry_fingerprint": fingerprint,
        "areas": [
            {
                "area_id": area_id,
                "region_id": area_region[area_id],
                "service_count": stats[area_id]["service_count"],
                "net_weight_g": stats[area_id]["net_weight_g"],
            }
            for area_id in area_order
        ],
        "totals": totals,
    }
    unassigned_summary = {
        "schema": "waste-unassigned-summary-v1",
        "geometry_fingerprint": fingerprint,
        "reasons": [
            {"reason": reason, "event_count": value["event_count"], "net_weight_g": value["net_weight_g"]}
            for reason, value in sorted(reasons.items())
        ],
        "total_unassigned_count": unassigned_count,
        "total_unassigned_net_weight_g": unassigned_weight,
    }
    for name, value in (
        ("region_summary.json", region_summary),
        ("area_summary.json", area_summary),
        ("unassigned_summary.json", unassigned_summary),
    ):
        (output_dir / name).write_text(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
    summary = {
        "schema": "waste-reference-summary-v1",
        "geometry_fingerprint": fingerprint,
        "event_count": total_count,
        "assigned_event_count": assigned_count,
        "unassigned_event_count": unassigned_count,
        "boundary_event_count": sum(
            1
            for line in (output_dir / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
            if line and json.loads(line).get("boundary_flag")
        )
        if total_count
        else 0,
        "boundary_ratio": 0.0,
        "region_summary": region_summary,
    }
    if total_count:
        summary["boundary_ratio"] = summary["boundary_event_count"] / total_count
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    summary = build_reference(Path(args.manifest), Path(args.out))
    print(
        json.dumps(
            {
                "status": "ok",
                "event_count": summary["event_count"],
                "assigned_event_count": summary["assigned_event_count"],
                "unassigned_event_count": summary["unassigned_event_count"],
                "boundary_event_count": summary["boundary_event_count"],
                "boundary_ratio": summary["boundary_ratio"],
                "geometry_fingerprint": summary["geometry_fingerprint"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
