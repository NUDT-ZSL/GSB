"""Layered offset bands, deterministic joins and junction fillets."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from shapely import buffer, offset_curve
from shapely.geometry import LineString, Point, mapping
from shapely.ops import unary_union
from shapely.validation import make_valid

from .model import project_index
from .util import angle_deg, clean_value, unit


def _coords(geometry: Any) -> list[list[float]]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "LineString":
        return [[float(point[0]), float(point[1])] for point in geometry.coords]
    if geometry.geom_type == "LinearRing":
        return [[float(point[0]), float(point[1])] for point in geometry.coords]
    if hasattr(geometry, "geoms"):
        result: list[list[float]] = []
        for part in geometry.geoms:
            result.extend(_coords(part))
        return result
    return []


def _geometry_payload(geometry: Any) -> dict[str, Any]:
    if geometry is None or geometry.is_empty:
        return {"type": "GeometryCollection", "geometries": []}
    return clean_value(mapping(geometry))


def _branch_line(axis_branch: dict[str, Any]) -> LineString:
    coordinates = [
        (float(sample["x"]), float(sample["y"]))
        for sample in axis_branch["samples"]
    ]
    return LineString(coordinates)


def _max_turn_angle(line: LineString) -> float:
    coordinates = np.asarray(line.coords, dtype=float)
    if len(coordinates) < 3:
        return 0.0
    vectors = np.diff(coordinates, axis=0)
    headings = np.asarray(
        [angle_deg(unit(vector)) for vector in vectors], dtype=float
    )
    diffs = np.abs((np.diff(headings) + 180.0) % 360.0 - 180.0)
    return float(np.max(diffs)) if len(diffs) else 0.0


def _shapely_join(method: str) -> str:
    return "mitre" if method == "miter" else method


def _choose_join_style(
    line: LineString, miter_limit: float
) -> tuple[str, float, float]:
    max_turn = _max_turn_angle(line)
    ratio = 1.0 if max_turn <= 1e-9 else 1.0 / max(
        math.cos(math.radians(max_turn) / 2.0), 1e-9
    )
    if max_turn <= 60.0 and ratio <= miter_limit:
        return "miter", max_turn, ratio
    return "round", max_turn, ratio


def _safe_offset(
    line: LineString,
    distance: float,
    *,
    join_style: str,
    miter_limit: float,
    quad_segs: int,
) -> tuple[LineString | None, bool]:
    if abs(distance) <= 1e-12:
        return LineString(line.coords), False
    try:
        result = offset_curve(
            line,
            distance,
            quad_segs=quad_segs,
            join_style=_shapely_join(join_style),
            mitre_limit=miter_limit,
        )
    except Exception:
        result = None
    if result is None or result.is_empty:
        return None, True
    # A folded inner offset can cross itself. Rounding the offset and taking
    # the noded union gives a stable, non-self-intersecting fallback while
    # preserving the requested radial distance.
    if not result.is_simple and join_style != "round":
        try:
            result = offset_curve(
                line,
                distance,
                quad_segs=quad_segs,
                join_style="round",
                mitre_limit=miter_limit,
            )
        except Exception:
            pass
    degraded = False
    if not result.is_simple:
        noded = unary_union(result)
        if noded.is_empty:
            return None, True
        if noded.geom_type == "LineString":
            result = noded
        elif noded.geom_type == "MultiLineString":
            result = max(noded.geoms, key=lambda item: item.length)
        else:
            result = None
        degraded = True
    if result is None or result.is_empty:
        return None, True
    if result.geom_type == "MultiLineString":
        result = max(result.geoms, key=lambda item: item.length)
    return result if result.geom_type == "LineString" else None, degraded


def _safe_polygon(geometry: Any) -> tuple[Any, bool]:
    if geometry is None or geometry.is_empty:
        return geometry, False
    if geometry.is_valid:
        return geometry, False
    repaired = make_valid(geometry)
    if repaired.geom_type in {"Polygon", "MultiPolygon"}:
        return repaired, True
    polygons = [
        part
        for part in getattr(repaired, "geoms", [])
        if part.geom_type in {"Polygon", "MultiPolygon"}
    ]
    if not polygons:
        return unary_union([]), True
    return unary_union(polygons), True


def _junction_payloads(
    project: dict[str, Any],
    axis: dict[str, Any],
) -> list[dict[str, Any]]:
    index = project_index(project)
    axis_by_branch = {branch["id"]: branch for branch in axis["branches"]}
    half_width = float(project["config"]["design_width"]) / 2.0
    layers = project["config"]["stroke_layers"]
    junctions: list[dict[str, Any]] = []
    for connection in project["connections"]:
        node = index["points"][connection["node_ref"]]
        parent_axis = axis_by_branch.get(connection["parent_branch"])
        child_axis = axis_by_branch.get(connection["child_branch"])
        if parent_axis is None or child_axis is None:
            continue
        node_point = np.array([node["x"], node["y"]], dtype=float)

        parent_heading = None
        best = math.inf
        for sample in parent_axis["samples"]:
            delta = abs(sample["chainage"] - node["chainage"])
            if delta < best:
                best = delta
                parent_heading = float(sample["heading_deg"])
        child_heading = float(child_axis["samples"][0]["heading_deg"])
        for sample in child_axis["samples"]:
            if sample["chainage"] >= node["chainage"] + 0.25:
                child_heading = float(sample["heading_deg"])
                break
        if parent_heading is None:
            parent_heading = child_heading
        fork_angle = (child_heading - parent_heading + 180.0) % 360.0 - 180.0

        layer_payloads = []
        for layer in layers:
            inner_radius = half_width * float(layer["inner_ratio"])
            outer_radius = half_width * float(layer["outer_ratio"])
            outer_disk = Point(node_point).buffer(
                outer_radius, quad_segs=int(project["config"]["offset_quad_segs"])
            )
            if inner_radius <= 1e-12:
                annulus = outer_disk
            else:
                inner_disk = Point(node_point).buffer(
                    inner_radius, quad_segs=int(project["config"]["offset_quad_segs"])
                )
                annulus = outer_disk.difference(inner_disk)
            annulus, repaired = _safe_polygon(annulus)
            layer_payloads.append(
                {
                    "layer_id": layer["id"],
                    "inner_radius": inner_radius,
                    "outer_radius": outer_radius,
                    "join_method": "round_join",
                    "geometry": _geometry_payload(annulus),
                    "repaired": repaired,
                }
            )
        junctions.append(
            {
                "id": connection["id"],
                "kind": connection["kind"],
                "node_ref": connection["node_ref"],
                "point": node_point.tolist(),
                "parent_branch": connection["parent_branch"],
                "child_branch": connection["child_branch"],
                "parent_heading_deg": parent_heading,
                "child_heading_deg": child_heading,
                "fork_angle_deg": fork_angle,
                "fillet_radius": half_width
                * max(float(layer["outer_ratio"]) for layer in layers),
                "join_method": "round_join",
                "layers": layer_payloads,
            }
        )
    return junctions


def build_strokes(
    project: dict[str, Any],
    axis: dict[str, Any],
    cache: Any | None = None,
) -> dict[str, Any]:
    """Generate nested plan-view stroke layers and per-branch offset lines."""
    config = project["config"]
    half_width = float(config["design_width"]) / 2.0
    layers = config["stroke_layers"]
    quad_segs = int(config["offset_quad_segs"])
    miter_limit = float(config["miter_limit"])
    axis_lines: dict[str, LineString] = {}
    branch_join: dict[str, dict[str, Any]] = {}
    for branch in axis["branches"]:
        line = _branch_line(branch)
        axis_lines[branch["id"]] = line
        method, turn, ratio = _choose_join_style(line, miter_limit)
        branch_join[branch["id"]] = {
            "method": method,
            "max_turn_deg": turn,
            "max_miter_ratio": ratio,
            "miter_limit": miter_limit,
        }

    network_lines = list(axis_lines.values())
    junction_payloads = _junction_payloads(project, axis)

    layer_payloads: list[dict[str, Any]] = []
    for layer in layers:
        layer_key = None
        if cache is not None:
            layer_key = cache.key(
                "stroke_layer_network",
                {
                    "design_width": half_width,
                    "layer": layer,
                    "axis": [
                        branch["samples"] for branch in axis["branches"]
                    ],
                    "quad_segs": quad_segs,
                    "miter_limit": miter_limit,
                    "branch_join": branch_join,
                },
            )
            cached_layer = cache.get(layer_key)
            if cached_layer is not None:
                layer_payloads.append(cached_layer)
                cache.note_reuse(layer_key, f"stroke_layer_network:{layer['id']}")
                continue
        inner_distance = half_width * float(layer["inner_ratio"])
        outer_distance = half_width * float(layer["outer_ratio"])
        outer_geometries = []
        inner_geometries = []
        for branch_id, line in axis_lines.items():
            join = branch_join[branch_id]["method"]
            outer_geometries.append(
                buffer(
                    line,
                    outer_distance,
                    quad_segs=quad_segs,
                    cap_style="round",
                    join_style=_shapely_join(join),
                    mitre_limit=miter_limit,
                )
            )
            if inner_distance > 1e-12:
                inner_geometries.append(
                    buffer(
                        line,
                        inner_distance,
                        quad_segs=quad_segs,
                        cap_style="round",
                        join_style=_shapely_join(join),
                        mitre_limit=miter_limit,
                    )
                )
        outer = unary_union(outer_geometries)
        if inner_geometries:
            inner = unary_union(inner_geometries)
            band = outer.difference(inner)
        else:
            band = outer
        band, repaired = _safe_polygon(band)
        layer_payload = {
            "id": layer["id"],
            "name": layer["name"],
            "color": layer["color"],
            "inner_ratio": layer["inner_ratio"],
            "outer_ratio": layer["outer_ratio"],
            "inner_offset": inner_distance,
            "outer_offset": outer_distance,
            "nominal_width": outer_distance - inner_distance,
            "join_method": (
                "mixed_miter_round_join"
                if any(item["method"] != "miter" for item in branch_join.values())
                else "miter_with_round_junctions"
            ),
            "geometry": _geometry_payload(band),
            "repaired": repaired,
        }
        if cache is not None:
            cache.put(layer_key, f"stroke_layer_network:{layer['id']}", layer_payload)
        layer_payloads.append(layer_payload)

    branch_band_payloads: list[dict[str, Any]] = []
    branch_offset_payloads: list[dict[str, Any]] = []
    for branch in axis["branches"]:
        branch_id = branch["id"]
        line = axis_lines[branch_id]
        join = branch_join[branch_id]
        for layer in layers:
            branch_layer_key = None
            if cache is not None:
                branch_layer_key = cache.key(
                    "stroke_branch_layer",
                    {
                        "branch_id": branch_id,
                        "axis_samples": branch["samples"],
                        "design_width": half_width,
                        "layer": layer,
                        "join": join,
                        "miter_limit": miter_limit,
                        "quad_segs": quad_segs,
                    },
                )
                cached_branch = cache.get(branch_layer_key)
                if cached_branch is not None:
                    branch_band_payloads.append(cached_branch["band"])
                    branch_offset_payloads.extend(cached_branch["offsets"])
                    cache.note_reuse(
                        branch_layer_key,
                        f"stroke_branch_layer:{branch_id}:{layer['id']}",
                    )
                    continue
            inner_distance = half_width * float(layer["inner_ratio"])
            outer_distance = half_width * float(layer["outer_ratio"])
            raw_outer = buffer(
                line,
                outer_distance,
                quad_segs=quad_segs,
                cap_style="round",
                join_style=_shapely_join(join["method"]),
                mitre_limit=miter_limit,
            )
            if inner_distance > 1e-12:
                raw_inner = buffer(
                    line,
                    inner_distance,
                    quad_segs=quad_segs,
                    cap_style="round",
                    join_style=_shapely_join(join["method"]),
                    mitre_limit=miter_limit,
                )
                branch_band = raw_outer.difference(raw_inner)
            else:
                branch_band = raw_outer
            branch_band, repaired = _safe_polygon(branch_band)
            band_payload = {
                "id": f"{branch_id}:{layer['id']}",
                "branch_id": branch_id,
                "layer_id": layer["id"],
                "join_method": join["method"],
                "geometry": _geometry_payload(branch_band),
                "repaired": repaired,
            }
            branch_band_payloads.append(band_payload)
            offset_payloads = []
            for side, sign in (("left", 1.0), ("right", -1.0)):
                inner_line, inner_degraded = _safe_offset(
                    line,
                    sign * inner_distance,
                    join_style=join["method"],
                    miter_limit=miter_limit,
                    quad_segs=quad_segs,
                )
                outer_line, outer_degraded = _safe_offset(
                    line,
                    sign * outer_distance,
                    join_style=join["method"],
                    miter_limit=miter_limit,
                    quad_segs=quad_segs,
                )
                offset_payloads.append(
                    {
                        "id": f"{branch_id}:{layer['id']}:{side}",
                        "branch_id": branch_id,
                        "layer_id": layer["id"],
                        "side": side,
                        "join_method": join["method"],
                        "inner_offset_line": _coords(inner_line),
                        "outer_offset_line": _coords(outer_line),
                        "degraded": bool(inner_degraded or outer_degraded),
                    }
                )
            branch_offset_payloads.extend(offset_payloads)
            if cache is not None:
                cache.put(
                    branch_layer_key,
                    f"stroke_branch_layer:{branch_id}:{layer['id']}",
                    {"band": band_payload, "offsets": offset_payloads},
                )

    return clean_value(
        {
            "schema": "mine-survey-strokes/v1",
            "project_id": project["project_id"],
            "coordinate_system": "plan_xy",
            "design_width": float(config["design_width"]),
            "half_width": half_width,
            "layer_bands": layer_payloads,
            "branch_bands": branch_band_payloads,
            "branch_offset_lines": branch_offset_payloads,
            "junctions": junction_payloads,
            "join_summary": {
                "branches": branch_join,
                "junction_method": "round_join",
                "outer_spike_guard": "miter_limit",
                "inner_fold_guard": "round_join_fallback_and_noded_union",
            },
        }
    )
