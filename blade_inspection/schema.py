from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .errors import GeometryError, SchemaError
from .util import digest_json


@dataclass
class ValidatedSample:
    data: dict[str, Any]
    vertices_before: np.ndarray
    displacements: np.ndarray
    triangles: np.ndarray
    regions: list[dict[str, Any]]
    point_indices: list[int]
    point_positions: np.ndarray
    connections: list[list[int]]
    segment_regions: list[str]
    layers: list[dict[str, Any]]
    join_rule: dict[str, Any]
    width_profiles: list[dict[str, Any]]
    detection_params: dict[str, float]
    analysis_params: dict[str, float]
    sample_digest: str

    @property
    def vertices_after(self) -> np.ndarray:
        return self.vertices_before + self.displacements

    def region_for_x(self, x: float) -> str:
        for region in self.regions:
            lo, hi = region["x_range"]
            if float(lo) <= x < float(hi):
                return str(region["region"])
        return str(self.regions[-1]["region"])

    def region_range(self, name: str) -> tuple[float, float]:
        for region in self.regions:
            if region["region"] == name:
                return tuple(float(v) for v in region["x_range"])
        raise GeometryError(f"unknown region: {name}", region=name)


def _required(obj: dict[str, Any], key: str, path: str, *, kind: type | tuple[type, ...] = object) -> Any:
    if not isinstance(obj, dict) or key not in obj:
        raise SchemaError(f"{path}.{key}" if path else key)
    value = obj[key]
    if kind is not object and not isinstance(value, kind):
        raise SchemaError(
            f"{path}.{key}" if path else key,
            f"invalid type at {(path + '.' + key) if path else key}",
        )
    return value


def _finite_array(value: Any, field_path: str, shape_tail: tuple[int, ...] | None = None) -> np.ndarray:
    try:
        array = np.asarray(value, dtype=float)
    except (TypeError, ValueError) as exc:
        raise SchemaError(field_path, f"invalid numeric array at {field_path}") from exc
    if array.ndim == 0 or array.size == 0:
        raise SchemaError(field_path)
    if shape_tail is not None and tuple(array.shape[-len(shape_tail):]) != shape_tail:
        raise SchemaError(field_path, f"invalid shape at {field_path}: {array.shape}")
    if not np.all(np.isfinite(array)):
        raise GeometryError(
            f"non-finite numeric value at {field_path}",
            region="all",
            field_path=field_path,
        )
    return array


def _parse_points(path: dict[str, Any]) -> tuple[list[int], np.ndarray, list[dict[str, Any]]]:
    records = _required(path, "points", "path", kind=list)
    if not records:
        raise GeometryError("path has no point records", region="all", path_segment_index=0)
    indices: list[int] = []
    positions: list[np.ndarray] = []
    normalized: list[dict[str, Any]] = []
    for ordinal, record in enumerate(records):
        field = f"path.points[{ordinal}]"
        if isinstance(record, dict):
            index = _required(record, "index", field, kind=int)
            position = _required(record, "position", field, kind=list)
            item = copy.deepcopy(record)
        elif isinstance(record, (list, tuple)):
            index = ordinal
            position = record
            item = {"index": ordinal, "position": [float(v) for v in record]}
        else:
            raise SchemaError(field, f"invalid path point record at {field}")
        array = _finite_array(position, f"{field}.position", (3,))
        indices.append(int(index))
        positions.append(array)
        item["index"] = int(index)
        item["position"] = [float(v) for v in array]
        normalized.append(item)
    if indices != sorted(indices) or len(set(indices)) != len(indices):
        bad = _first_monotonic_violation(indices)
        raise GeometryError(
            "path point indices must be strictly increasing",
            region=str(normalized[bad].get("region", "all")),
            path_segment_index=max(0, bad - 1),
            field_path=f"path.points[{bad}].index",
        )
    return indices, np.vstack(positions), normalized


def _first_monotonic_violation(indices: list[int]) -> int:
    for index in range(1, len(indices)):
        if indices[index] <= indices[index - 1]:
            return index
    return 0


def _parse_connections(
    path: dict[str, Any],
    point_indices: list[int],
    point_records: list[dict[str, Any]],
) -> list[list[int]]:
    raw = _required(path, "connections", "path", kind=list)
    if not raw:
        raise GeometryError("path has no connections", region="all", path_segment_index=0)
    by_index = {value: position for position, value in enumerate(point_indices)}
    edges: list[tuple[int, int]] = []
    for ordinal, record in enumerate(raw):
        field = f"path.connections[{ordinal}]"
        if isinstance(record, dict):
            if "start" in record and "end" in record:
                a, b = record["start"], record["end"]
            elif "from" in record and "to" in record:
                a, b = record["from"], record["to"]
            elif "source" in record and "target" in record:
                a, b = record["source"], record["target"]
            else:
                raise SchemaError(field, f"invalid connection record at {field}")
        elif isinstance(record, (list, tuple)) and len(record) == 2:
            a, b = record
        else:
            raise SchemaError(field, f"invalid connection record at {field}")
        if not isinstance(a, int) or not isinstance(b, int):
            raise SchemaError(field, f"connection endpoints must be integers at {field}")
        if a not in by_index or b not in by_index:
            raise GeometryError(
                f"connection {ordinal} references an unknown path point",
                region="all",
                path_segment_index=ordinal,
                field_path=field,
            )
        if a == b:
            raise GeometryError(
                f"connection {ordinal} is degenerate",
                region="all",
                path_segment_index=ordinal,
                field_path=field,
            )
        edges.append((a, b))

    adjacency: dict[int, list[int]] = {value: [] for value in point_indices}
    for a, b in edges:
        adjacency[a].append(b)
        adjacency[b].append(a)
    if any(len(neighbours) > 2 for neighbours in adjacency.values()):
        bad = next(value for value, neighbours in adjacency.items() if len(neighbours) > 2)
        bad_segment = next(i for i, edge in enumerate(edges) if bad in edge)
        raise GeometryError(
            "path connections contain a branch",
            region=str(point_records[by_index[bad]].get("region", "all")),
            path_segment_index=bad_segment,
        )
    if len(edges) >= len(point_indices):
        cycle_index = _find_cycle(edges, point_indices)
        raise GeometryError(
            "path connections contain a cycle",
            region="all",
            path_segment_index=cycle_index,
        )
    endpoints = [value for value in point_indices if len(adjacency[value]) == 1]
    if len(endpoints) != 2:
        raise GeometryError(
            "path connections must form one open chain",
            region="all",
            path_segment_index=0,
        )
    start = min(endpoints)
    sequence = [start]
    previous = None
    current = start
    while True:
        candidates = [value for value in adjacency[current] if value != previous]
        if not candidates:
            break
        nxt = candidates[0]
        sequence.append(nxt)
        previous, current = current, nxt
        if current == start:
            raise GeometryError(
                "path connections contain a cycle",
                region="all",
                path_segment_index=len(sequence) - 2,
            )
    if len(sequence) != len(point_indices) or len(set(sequence)) != len(set(point_indices)):
        raise GeometryError(
            "path connections do not cover all points in one chain",
            region="all",
            path_segment_index=0,
        )
    if sequence != sorted(sequence):
        bad = _first_monotonic_violation(sequence)
        raise GeometryError(
            "connection traversal is not monotonic in point index",
            region=str(point_records[by_index[sequence[bad]]].get("region", "all")),
            path_segment_index=max(0, bad - 1),
        )
    return [[sequence[index], sequence[index + 1]] for index in range(len(sequence) - 1)]


def _find_cycle(edges: list[tuple[int, int]], vertices: Iterable[int]) -> int:
    parent = {value: value for value in vertices}

    def find(value: int) -> int:
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    for index, (a, b) in enumerate(edges):
        ra, rb = find(a), find(b)
        if ra == rb:
            return index
        parent[ra] = rb
    return 0


def _validate_mesh(raw: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]]]:
    mesh = _required(raw, "mesh", "", kind=dict)
    vertices = _finite_array(
        _required(mesh, "vertices", "mesh", kind=list), "mesh.vertices", (3,)
    )
    triangles_raw = _required(mesh, "triangles", "mesh", kind=list)
    triangles = np.asarray(triangles_raw, dtype=int)
    if triangles.ndim != 2 or triangles.shape[1] != 3 or triangles.shape[0] == 0:
        raise GeometryError(
            "mesh triangles must be an N x 3 array",
            region="all",
            path_segment_index=0,
            field_path="mesh.triangles",
        )
    if np.any(triangles < 0) or np.any(triangles >= len(vertices)):
        raise GeometryError(
            "mesh triangle index is outside the vertex array",
            region="all",
            path_segment_index=0,
            field_path="mesh.triangles",
        )
    if np.any(
        (triangles[:, 0] == triangles[:, 1])
        | (triangles[:, 1] == triangles[:, 2])
        | (triangles[:, 2] == triangles[:, 0])
    ):
        raise GeometryError(
            "mesh contains a degenerate triangle",
            region="all",
            path_segment_index=0,
            field_path="mesh.triangles",
        )
    p0 = vertices[triangles[:, 0]]
    p1 = vertices[triangles[:, 1]]
    p2 = vertices[triangles[:, 2]]
    areas = np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1) * 0.5
    if np.any(areas <= 1e-10):
        bad_triangle = int(np.argmin(areas))
        triangle_x = float(np.mean(vertices[triangles[bad_triangle], 0]))
        region = _region_from_ranges(mesh, triangle_x)
        raise GeometryError(
            "mesh contains a zero-area triangle",
            region=region,
            path_segment_index=0,
            field_path=f"mesh.triangles[{bad_triangle}]",
        )
    regions_raw = _required(mesh, "regions", "mesh", kind=list)
    regions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ordinal, region in enumerate(regions_raw):
        field = f"mesh.regions[{ordinal}]"
        if not isinstance(region, dict):
            raise SchemaError(field)
        name = _required(region, "region", field, kind=str)
        x_range = _required(region, "x_range", field, kind=(list, tuple))
        if len(x_range) != 2:
            raise SchemaError(f"{field}.x_range")
        lo, hi = float(x_range[0]), float(x_range[1])
        if not math.isfinite(lo) or not math.isfinite(hi) or lo >= hi:
            raise GeometryError(
                "invalid region x_range",
                region=name,
                path_segment_index=0,
                field_path=f"{field}.x_range",
            )
        if name in seen:
            raise GeometryError(
                "duplicate region name",
                region=name,
                path_segment_index=0,
                field_path=f"{field}.region",
            )
        seen.add(name)
        regions.append({"region": name, "x_range": [lo, hi]})
    if not regions:
        raise GeometryError(
            "mesh regions are empty",
            region="all",
            path_segment_index=0,
            field_path="mesh.regions",
        )
    return vertices, triangles, regions


def _region_from_ranges(mesh: dict[str, Any], x: float) -> str:
    for region in mesh.get("regions", []):
        try:
            lo, hi = float(region["x_range"][0]), float(region["x_range"][1])
        except (KeyError, IndexError, TypeError):
            continue
        if lo <= x < hi:
            return str(region["region"])
    return "all"


def _validate_displacements(raw: dict[str, Any], vertex_count: int) -> np.ndarray:
    deformation = _required(raw, "deformation", "", kind=dict)
    displacements = _finite_array(
        _required(deformation, "vertex_displacements", "deformation", kind=list),
        "deformation.vertex_displacements",
        (3,),
    )
    if len(displacements) != vertex_count:
        raise GeometryError(
            "displacement count does not match mesh vertex count",
            region="all",
            path_segment_index=0,
            field_path="deformation.vertex_displacements",
            details={
                "mesh_vertices": int(vertex_count),
                "displacement_count": int(len(displacements)),
            },
        )
    return displacements


def _validate_stroke(raw: dict[str, Any]) -> tuple[
    list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], dict[str, float], dict[str, float]
]:
    stroke = _required(raw, "stroke", "", kind=dict)
    layers_raw = _required(stroke, "layers", "stroke", kind=list)
    if not layers_raw:
        raise GeometryError(
            "stroke layers are empty",
            region="all",
            path_segment_index=0,
            field_path="stroke.layers",
        )
    layers: list[dict[str, Any]] = []
    previous_width = math.inf
    seen_ids: set[str] = set()
    for ordinal, layer in enumerate(layers_raw):
        field = f"stroke.layers[{ordinal}]"
        if not isinstance(layer, dict):
            raise SchemaError(field)
        layer_id = _required(layer, "layer_id", field, kind=str)
        if layer_id in seen_ids:
            raise GeometryError(
                "duplicate stroke layer id",
                region="all",
                path_segment_index=0,
                field_path=f"{field}.layer_id",
            )
        seen_ids.add(layer_id)
        if "half_width" in layer:
            half_width = float(layer["half_width"])
        elif "width" in layer:
            half_width = float(layer["width"]) * 0.5
        else:
            raise SchemaError(f"{field}.half_width")
        if not math.isfinite(half_width) or half_width <= 0.0:
            raise GeometryError(
                "stroke layer half_width must be positive",
                region="all",
                path_segment_index=0,
                field_path=f"{field}.half_width",
            )
        if half_width >= previous_width:
            raise GeometryError(
                "stroke layer widths must be strictly decreasing",
                region="all",
                path_segment_index=0,
                field_path=f"{field}.half_width",
                details={"previous_half_width": previous_width, "half_width": half_width},
            )
        previous_width = half_width
        normalized = copy.deepcopy(layer)
        normalized["half_width"] = half_width
        normalized.setdefault("design_width", 2.0 * half_width)
        normalized.setdefault("color", "#60a5fa")
        normalized.setdefault("opacity", 0.75)
        layers.append(normalized)

    join_rule = copy.deepcopy(_required(stroke, "corner_join_rule", "stroke", kind=dict))
    join_type = _required(join_rule, "type", "stroke.corner_join_rule", kind=str)
    if join_type not in {"miter", "bevel", "round"}:
        raise GeometryError(
            f"unsupported corner join type: {join_type}",
            region="all",
            path_segment_index=0,
            field_path="stroke.corner_join_rule.type",
        )
    join_rule.setdefault("miter_limit", 2.0)
    join_rule.setdefault("fallback", "bevel")
    join_rule.setdefault("inner_join", "bevel")
    join_rule.setdefault("round_segments", 6)
    if float(join_rule["miter_limit"]) <= 1.0:
        raise GeometryError(
            "miter_limit must be greater than one",
            region="all",
            path_segment_index=0,
            field_path="stroke.corner_join_rule.miter_limit",
        )

    width_profile_raw = stroke.get("width_profile", {"segments": []})
    if not isinstance(width_profile_raw, dict):
        raise SchemaError("stroke.width_profile")
    profiles_raw = width_profile_raw.get("segments", [])
    if not isinstance(profiles_raw, list):
        raise SchemaError("stroke.width_profile.segments")
    profiles = []
    for ordinal, profile in enumerate(profiles_raw):
        if not isinstance(profile, dict):
            raise SchemaError(f"stroke.width_profile.segments[{ordinal}]")
        p = copy.deepcopy(profile)
        p["segment_index"] = int(profile.get("segment_index", ordinal))
        p["start_scale"] = float(profile.get("start_scale", 1.0))
        p["end_scale"] = float(profile.get("end_scale", 1.0))
        if p["start_scale"] <= 0 or p["end_scale"] <= 0:
            raise GeometryError(
                "width profile scales must be positive",
                region="all",
                path_segment_index=p["segment_index"],
                field_path=f"stroke.width_profile.segments[{ordinal}]",
            )
        profiles.append(p)

    detection = copy.deepcopy(stroke.get("detection", {}))
    detection.setdefault("width_jump_threshold", 0.025)
    detection.setdefault("coverage_min_ratio", 0.65)
    detection.setdefault("self_intersection_tolerance", 0.0035)
    detection = {key: float(value) for key, value in detection.items()}
    analysis = copy.deepcopy(stroke.get("analysis", {}))
    analysis.setdefault("region_deviation_threshold", 0.020)
    analysis.setdefault("projection_tolerance_ratio", 0.08)
    analysis = {key: float(value) for key, value in analysis.items()}
    for key, value in {**detection, **analysis}.items():
        if not math.isfinite(value) or value < 0:
            raise GeometryError(
                f"invalid non-negative parameter: {key}",
                region="all",
                path_segment_index=0,
                field_path=f"stroke.detection.{key}",
            )
    return layers, join_rule, profiles, detection, analysis


def _segment_regions(
    connections: list[list[int]],
    records: list[dict[str, Any]],
    by_index: dict[int, int],
    regions: list[dict[str, Any]],
) -> list[str]:
    names = {str(region["region"]) for region in regions}
    out = []
    for ordinal, (a, b) in enumerate(connections):
        record_a = records[by_index[a]]
        record_b = records[by_index[b]]
        endpoint_regions = [
            str(value)
            for value in (record_a.get("region"), record_b.get("region"))
            if value is not None
        ]
        for endpoint_region in endpoint_regions:
            if endpoint_region not in names:
                raise GeometryError(
                    f"path segment uses unknown region: {endpoint_region}",
                    region=endpoint_region,
                    path_segment_index=ordinal,
                )
        region = record_a.get("region") or record_b.get("region")
        if region is None:
            x = 0.5 * (float(record_a["position"][0]) + float(record_b["position"][0]))
            region = next(
                (
                    str(item["region"])
                    for item in regions
                    if float(item["x_range"][0]) <= x < float(item["x_range"][1])
                ),
                str(regions[-1]["region"]),
            )
        if str(region) not in names:
            raise GeometryError(
                f"path segment uses unknown region: {region}",
                region=str(region),
                path_segment_index=ordinal,
            )
        out.append(str(region))
    return out


def _validate_cylinder_truth(raw: dict[str, Any]) -> None:
    truth = _required(raw, "cylinder_truth", "", kind=dict)
    radius = float(_required(truth, "radius", "cylinder_truth", kind=(int, float)))
    if not math.isfinite(radius) or radius <= 0.0:
        raise GeometryError(
            "cylinder radius must be positive",
            region="root",
            path_segment_index=0,
            field_path="cylinder_truth.radius",
        )
    cylinder_range = _required(
        truth, "cylinder_range", "cylinder_truth", kind=(list, tuple)
    )
    if len(cylinder_range) != 2:
        raise SchemaError("cylinder_truth.cylinder_range")
    lo, hi = float(cylinder_range[0]), float(cylinder_range[1])
    if not math.isfinite(lo) or not math.isfinite(hi) or lo >= hi:
        raise GeometryError(
            "cylinder range is invalid",
            region="root",
            path_segment_index=0,
            field_path="cylinder_truth.cylinder_range",
        )
    widths = _required(truth, "analytic_widths", "cylinder_truth", kind=list)
    joins = _required(truth, "analytic_joins", "cylinder_truth", kind=list)
    for ordinal, item in enumerate(widths):
        field = f"cylinder_truth.analytic_widths[{ordinal}]"
        if not isinstance(item, dict):
            raise SchemaError(field)
        _required(item, "path_point_index", field, kind=int)
        _required(item, "layer_id", field, kind=str)
        value = float(_required(item, "analytic_width", field, kind=(int, float)))
        if not math.isfinite(value) or value <= 0:
            raise GeometryError(
                "analytic width must be positive",
                region="root",
                path_segment_index=0,
                field_path=f"{field}.analytic_width",
            )
    for ordinal, item in enumerate(joins):
        field = f"cylinder_truth.analytic_joins[{ordinal}]"
        if not isinstance(item, dict):
            raise SchemaError(field)
        _required(item, "path_point_index", field, kind=int)
        _required(item, "layer_id", field, kind=str)
        ratio = float(_required(item, "miter_ratio", field, kind=(int, float)))
        amount = float(
            _required(item, "analytic_miter_amount", field, kind=(int, float))
        )
        if not math.isfinite(ratio) or ratio < 1.0 or not math.isfinite(amount):
            raise GeometryError(
                "analytic miter value is invalid",
                region="root",
                path_segment_index=0,
                field_path=field,
            )


def validate_sample(raw: dict[str, Any]) -> ValidatedSample:
    if not isinstance(raw, dict):
        raise SchemaError("$", "sample root must be a JSON object")
    _required(raw, "schema_version", "", kind=str)
    _required(raw, "sample_id", "", kind=str)
    _required(raw, "seed", "", kind=int)
    vertices, triangles, regions = _validate_mesh(raw)
    displacements = _validate_displacements(raw, len(vertices))
    path = _required(raw, "path", "", kind=dict)
    point_indices, point_positions, point_records = _parse_points(path)
    connections = _parse_connections(path, point_indices, point_records)
    by_index = {value: position for position, value in enumerate(point_indices)}
    segment_regions = _segment_regions(connections, point_records, by_index, regions)
    layers, join_rule, profiles, detection, analysis = _validate_stroke(raw)
    _validate_cylinder_truth(raw)
    if profiles:
        valid_profile_indices = {profile["segment_index"] for profile in profiles}
        if any(index < 0 or index >= len(connections) for index in valid_profile_indices):
            bad = next(
                index
                for index in sorted(valid_profile_indices)
                if index < 0 or index >= len(connections)
            )
            raise GeometryError(
                "width profile references an unknown path segment",
                region=segment_regions[min(max(0, bad), len(segment_regions) - 1)],
                path_segment_index=bad,
                field_path="stroke.width_profile.segments",
            )
    digest = str(raw.get("sample_digest") or digest_json(raw))
    return ValidatedSample(
        data=copy.deepcopy(raw),
        vertices_before=vertices,
        displacements=displacements,
        triangles=triangles,
        regions=regions,
        point_indices=point_indices,
        point_positions=point_positions,
        connections=connections,
        segment_regions=segment_regions,
        layers=layers,
        join_rule=join_rule,
        width_profiles=profiles,
        detection_params=detection,
        analysis_params=analysis,
        sample_digest=digest,
    )
