from __future__ import annotations

import copy
import math
from typing import Any

import numpy as np

from .errors import segment_id
from .mesh import TriangleMesh
from .schema import ValidatedSample


def _unit(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    if length <= 1e-12:
        return np.zeros(3, dtype=float)
    return np.asarray(vector, dtype=float) / length


def _profile_map(sample: ValidatedSample) -> dict[int, dict[str, Any]]:
    return {int(profile["segment_index"]): profile for profile in sample.width_profiles}


def _profile_scale(profile: dict[str, Any] | None, fraction: float) -> float:
    if not profile:
        return 1.0
    start = float(profile.get("start_scale", 1.0))
    end = float(profile.get("end_scale", 1.0))
    return float(start + (end - start) * max(0.0, min(1.0, fraction)))


def _offset_vertex(
    mesh: TriangleMesh,
    point: np.ndarray,
    side_vector: np.ndarray,
    offset: float,
    tolerance: float,
) -> dict[str, Any]:
    raw = point + float(offset) * side_vector
    projection = mesh.closest_point(raw)
    return {
        "position": [float(v) for v in projection.position],
        "raw_position": [float(v) for v in raw],
        "projection_distance": float(projection.distance),
        "projected": bool(projection.distance <= tolerance),
        "triangle_index": int(projection.triangle_index),
    }


def _build_segment_piece(
    sample: ValidatedSample,
    layer: dict[str, Any],
    centerline_segment: dict[str, Any],
    mesh: TriangleMesh,
    profile: dict[str, Any] | None,
    tolerance: float,
) -> dict[str, Any]:
    segment_index = int(centerline_segment["segment_index"])
    if centerline_segment["failed_projection"] or not centerline_segment["samples"]:
        return {
            "segment_index": segment_index,
            "segment_id": segment_id(segment_index),
            "region": centerline_segment["region"],
            "failed": True,
            "failure_reason": centerline_segment["failure_reason"],
            "left": [],
            "right": [],
            "width_samples": [],
            "vertices": [],
            "triangles": [],
        }
    samples = centerline_segment["samples"]
    local_length = max(1e-12, float(centerline_segment["arc_length"]))
    left: list[dict[str, Any]] = []
    right: list[dict[str, Any]] = []
    widths: list[dict[str, Any]] = []
    vertices: list[dict[str, Any]] = []
    for local_index, record in enumerate(samples):
        fraction = float(record["arc_length_local"]) / local_length
        scale = _profile_scale(profile, fraction)
        half_width = float(layer["half_width"]) * scale
        design_width = float(layer.get("design_width", 2.0 * layer["half_width"]))
        position = np.asarray(record["position"], dtype=float)
        left_vector = np.asarray(record["left"], dtype=float)
        left_vertex = _offset_vertex(mesh, position, left_vector, half_width, tolerance)
        right_vertex = _offset_vertex(mesh, position, -left_vector, half_width, tolerance)
        projected_chord_width = float(
            np.linalg.norm(
                np.asarray(left_vertex["position"]) - np.asarray(right_vertex["position"])
            )
        )
        actual_width = float(2.0 * half_width)
        left_vertex.update(
            {
                "side": "left",
                "local_index": local_index,
                "arc_length": float(record["arc_length"]),
                "arc_length_local": float(record["arc_length_local"]),
                "half_width": half_width,
                "design_width": design_width,
                "actual_width": actual_width,
                "projected_chord_width": projected_chord_width,
                "segment_index": segment_index,
                "segment_id": segment_id(segment_index),
            }
        )
        right_vertex.update(
            {
                "side": "right",
                "local_index": local_index,
                "arc_length": float(record["arc_length"]),
                "arc_length_local": float(record["arc_length_local"]),
                "half_width": half_width,
                "design_width": design_width,
                "actual_width": actual_width,
                "segment_index": segment_index,
                "segment_id": segment_id(segment_index),
            }
        )
        left.append(left_vertex)
        right.append(right_vertex)
        widths.append(
            {
                "local_index": local_index,
                "arc_length": float(record["arc_length"]),
                "arc_length_local": float(record["arc_length_local"]),
                "path_point_index": record.get("path_point_index"),
                "half_width": half_width,
                "design_width": design_width,
                "actual_width": actual_width,
                "left_projected": bool(left_vertex["projected"]),
                "right_projected": bool(right_vertex["projected"]),
            }
        )
        vertices.append(left_vertex)
        vertices.append(right_vertex)
    triangles: list[list[int]] = []
    for index in range(len(samples) - 1):
        li = 2 * index
        ri = li + 1
        li_next = li + 2
        ri_next = li + 3
        triangles.append([li, ri, li_next])
        triangles.append([ri, ri_next, li_next])
    width_array = np.asarray([entry["actual_width"] for entry in widths], dtype=float)
    return {
        "segment_index": segment_index,
        "segment_id": segment_id(segment_index),
        "region": centerline_segment["region"],
        "failed": False,
        "failure_reason": None,
        "width_profile": {
            "start_scale": float(profile["start_scale"]) if profile else 1.0,
            "end_scale": float(profile["end_scale"]) if profile else 1.0,
        },
        "arc_length_start": float(centerline_segment["arc_length_start"]),
        "arc_length_end": float(centerline_segment["arc_length_end"]),
        "left": left,
        "right": right,
        "width_samples": widths,
        "width_statistics": {
            "start": float(width_array[0]) if len(width_array) else 0.0,
            "end": float(width_array[-1]) if len(width_array) else 0.0,
            "mean": float(np.mean(width_array)) if len(width_array) else 0.0,
            "min": float(np.min(width_array)) if len(width_array) else 0.0,
            "max": float(np.max(width_array)) if len(width_array) else 0.0,
        },
        "vertices": vertices,
        "triangles": triangles,
    }


def _join_side(
    *,
    side_sign: int,
    side_name: str,
    center: np.ndarray,
    normal: np.ndarray,
    previous_sample: dict[str, Any],
    next_sample: dict[str, Any],
    previous_half_width: float,
    next_half_width: float,
    join_rule: dict[str, Any],
    mesh: TriangleMesh,
    tolerance: float,
) -> dict[str, Any]:
    t_prev = np.asarray(previous_sample["tangent"], dtype=float)
    t_next = np.asarray(next_sample["tangent"], dtype=float)
    b_prev = float(side_sign) * np.asarray(previous_sample["left"], dtype=float)
    b_next = float(side_sign) * np.asarray(next_sample["left"], dtype=float)
    turn_sign = float(np.dot(np.cross(t_prev, t_next), normal))
    if abs(turn_sign) <= 1e-8:
        side_kind = "straight"
    elif float(side_sign) * turn_sign < 0.0:
        side_kind = "outer"
    else:
        side_kind = "inner"
    miter_sum = b_prev + b_next
    miter_direction = _unit(miter_sum)
    cos_half = float(np.dot(miter_direction, b_prev))
    ratio = 1.0 / max(1e-9, cos_half) if np.linalg.norm(miter_direction) > 0 else float("inf")
    miter_limit = float(join_rule.get("miter_limit", 2.0))
    fallback = str(join_rule.get("fallback", "bevel"))
    inner_rule = str(join_rule.get("inner_join", "bevel"))
    requested = str(join_rule.get("type", "miter"))
    inner_requested = False
    if side_kind == "inner":
        requested = inner_rule
        if inner_rule in {"trim", "miter"}:
            requested = "miter"
            inner_requested = True
    if requested == "miter" and math.isfinite(ratio) and ratio <= miter_limit:
        method = "miter"
    else:
        method = fallback if requested == "miter" else requested
    if method not in {"miter", "bevel", "round"}:
        method = "bevel"
    half_width = max(previous_half_width, next_half_width)
    inserted = None
    theoretical_miter_amount = float(half_width * ratio) if math.isfinite(ratio) else None
    applied_distance = None
    if method == "miter" and np.linalg.norm(miter_direction) > 0:
        miter_vertex = _offset_vertex(
            mesh,
            center,
            miter_direction,
            half_width * ratio,
            tolerance,
        )
        inserted = {
            "position": miter_vertex["position"],
            "arc_length": float(previous_sample["arc_length"]),
            "kind": "join",
            "side": side_name,
            "segment_index": int(previous_sample["path_segment_index"]),
            "segment_id": segment_id(int(previous_sample["path_segment_index"])),
            "path_segment_index": int(previous_sample["path_segment_index"]),
            "join_segment_indices": [
                int(previous_sample["path_segment_index"]),
                int(next_sample["path_segment_index"]),
            ],
            "projected": bool(miter_vertex["projected"]),
        }
        applied_distance = float(
            np.linalg.norm(np.asarray(inserted["position"]) - center)
        )
    reported_method = "trimmed_miter" if inner_requested and method == "miter" else method
    return {
        "side": side_name,
        "classification": side_kind,
        "method": reported_method,
        "miter_ratio": float(ratio) if math.isfinite(ratio) else None,
        "miter_limit": miter_limit,
        "miter_amount": theoretical_miter_amount,
        "applied_offset_distance": applied_distance,
        "previous_half_width": float(previous_half_width),
        "next_half_width": float(next_half_width),
        "insert": inserted,
    }


def _build_join(
    sample: ValidatedSample,
    layer: dict[str, Any],
    previous_piece: dict[str, Any],
    next_piece: dict[str, Any],
    mesh: TriangleMesh,
    tolerance: float,
) -> dict[str, Any] | None:
    if previous_piece["failed"] or next_piece["failed"]:
        return None
    if not previous_piece["left"] or not next_piece["left"]:
        return None
    prev_arc_sample = previous_piece.get("centerline_end")
    next_arc_sample = next_piece.get("centerline_start")
    if prev_arc_sample is None or next_arc_sample is None:
        return None
    center = np.asarray(prev_arc_sample["position"], dtype=float)
    normal = _unit(
        0.5
        * (
            np.asarray(prev_arc_sample["normal"], dtype=float)
            + np.asarray(next_arc_sample["normal"], dtype=float)
        )
    )
    previous_half = float(previous_piece["left"][-1]["half_width"])
    next_half = float(next_piece["left"][0]["half_width"])
    left_side = _join_side(
        side_sign=1,
        side_name="left",
        center=center,
        normal=normal,
        previous_sample=prev_arc_sample,
        next_sample=next_arc_sample,
        previous_half_width=previous_half,
        next_half_width=next_half,
        join_rule=sample.join_rule,
        mesh=mesh,
        tolerance=tolerance,
    )
    right_side = _join_side(
        side_sign=-1,
        side_name="right",
        center=center,
        normal=normal,
        previous_sample=prev_arc_sample,
        next_sample=next_arc_sample,
        previous_half_width=previous_half,
        next_half_width=next_half,
        join_rule=sample.join_rule,
        mesh=mesh,
        tolerance=tolerance,
    )
    t_prev = np.asarray(prev_arc_sample["tangent"], dtype=float)
    t_next = np.asarray(next_arc_sample["tangent"], dtype=float)
    turn_angle = float(
        math.acos(max(-1.0, min(1.0, float(np.dot(t_prev, t_next)))))
    )

    boundary_left = [np.asarray(previous_piece["left"][-1]["position"], dtype=float)]
    if left_side["insert"] is not None:
        boundary_left.append(np.asarray(left_side["insert"]["position"], dtype=float))
    boundary_left.append(np.asarray(next_piece["left"][0]["position"], dtype=float))
    boundary_right = [np.asarray(previous_piece["right"][-1]["position"], dtype=float)]
    if right_side["insert"] is not None:
        boundary_right.append(np.asarray(right_side["insert"]["position"], dtype=float))
    boundary_right.append(np.asarray(next_piece["right"][0]["position"], dtype=float))
    loop = boundary_left + list(reversed(boundary_right))
    join_vertices = []
    for point in loop:
        join_vertices.append({"position": [float(v) for v in point]})
    center_vertex_index = len(join_vertices)
    join_vertices.append({"position": [float(v) for v in center]})
    join_triangles = []
    for index in range(len(loop) - 1):
        join_triangles.append([index, index + 1, center_vertex_index])
    join_triangles.append([len(loop) - 1, 0, center_vertex_index])
    return {
        "join_index": int(previous_piece["segment_index"]),
        "before_segment_index": int(previous_piece["segment_index"]),
        "before_segment_id": previous_piece["segment_id"],
        "after_segment_index": int(next_piece["segment_index"]),
        "after_segment_id": next_piece["segment_id"],
        "path_point_index": int(prev_arc_sample.get("path_point_index", -1))
        if prev_arc_sample.get("path_point_index") is not None
        else None,
        "position": [float(v) for v in center],
        "arc_length": float(prev_arc_sample["arc_length"]),
        "region": next_piece["region"],
        "turn_angle_rad": turn_angle,
        "turn_angle_deg": float(math.degrees(turn_angle)),
        "sides": {"left": left_side, "right": right_side},
        "vertices": join_vertices,
        "triangles": join_triangles,
    }


def _attach_centerline_markers(
    piece: dict[str, Any], centerline_segment: dict[str, Any]
) -> None:
    if centerline_segment["samples"]:
        piece["centerline_start"] = centerline_segment["samples"][0]
        piece["centerline_end"] = centerline_segment["samples"][-1]
    else:
        piece["centerline_start"] = None
        piece["centerline_end"] = None


def _boundary_point_from_vertex(vertex: dict[str, Any]) -> dict[str, Any]:
    return {
        "position": list(vertex["position"]),
        "arc_length": float(vertex["arc_length"]),
        "segment_index": int(vertex["segment_index"]),
        "segment_id": vertex["segment_id"],
        "kind": "segment",
        "side": vertex["side"],
    }


def _append_boundary_insert(
    boundary: list[dict[str, Any]], insert: dict[str, Any]
) -> None:
    last = np.asarray(boundary[-1]["position"], dtype=float) if boundary else None
    position = np.asarray(insert["position"], dtype=float)
    if last is not None and float(np.linalg.norm(position - last)) <= 1e-9:
        return
    boundary.append(copy.deepcopy(insert))


def _apply_join_to_boundary(
    boundary: list[dict[str, Any]],
    join: dict[str, Any],
    side: str,
    next_vertices: list[dict[str, Any]],
) -> bool:
    """Apply a join insert and return whether the next segment's first point
    should be skipped because the trimmed join has passed it.
    """
    side_record = join["sides"][side]
    insert = side_record["insert"]
    if insert is None:
        return False
    method = side_record["method"]
    point = np.asarray(insert["position"], dtype=float)
    if method != "trimmed_miter" or len(boundary) < 2 or len(next_vertices) < 2:
        _append_boundary_insert(boundary, insert)
        return False
    previous = np.asarray(boundary[-2]["position"], dtype=float)
    endpoint = np.asarray(boundary[-1]["position"], dtype=float)
    approach = endpoint - previous
    advance = point - endpoint
    if float(np.dot(approach, advance)) < -1e-12:
        boundary[-1] = copy.deepcopy(insert)
    else:
        _append_boundary_insert(boundary, insert)

    next_start = np.asarray(next_vertices[0]["position"], dtype=float)
    next_after = np.asarray(next_vertices[1]["position"], dtype=float)
    next_direction = next_after - next_start
    denominator = float(np.dot(next_direction, next_direction))
    if denominator <= 1e-15:
        return False
    projection = float(np.dot(point - next_start, next_direction) / denominator)
    return bool(0.0 < projection < 1.0)


def _assemble_boundary_runs(
    layer: dict[str, Any], segment_count: int
) -> list[dict[str, Any]]:
    pieces = {piece["segment_index"]: piece for piece in layer["segments"]}
    joins = {join["before_segment_index"]: join for join in layer["joins"]}
    runs: list[dict[str, Any]] = []
    current_segments: list[int] = []

    def finish_run() -> None:
        nonlocal current_segments
        if not current_segments:
            return
        left: list[dict[str, Any]] = []
        right: list[dict[str, Any]] = []
        for position, segment_index in enumerate(current_segments):
            piece = pieces[segment_index]
            skip_first_left = False
            skip_first_right = False
            if position > 0:
                join = joins.get(current_segments[position - 1])
                if join is not None:
                    skip_first_left = _apply_join_to_boundary(
                        left, join, "left", piece["left"]
                    )
                    skip_first_right = _apply_join_to_boundary(
                        right, join, "right", piece["right"]
                    )
            for local_index, vertex in enumerate(piece["left"]):
                if local_index == 0 and skip_first_left:
                    continue
                point = _boundary_point_from_vertex(vertex)
                if position > 0 and local_index == 0:
                    last = np.asarray(left[-1]["position"], dtype=float)
                    current = np.asarray(point["position"], dtype=float)
                    if float(np.linalg.norm(current - last)) <= 1e-9:
                        continue
                left.append(point)
            for local_index, vertex in enumerate(piece["right"]):
                if local_index == 0 and skip_first_right:
                    continue
                point = _boundary_point_from_vertex(vertex)
                if position > 0 and local_index == 0:
                    last = np.asarray(right[-1]["position"], dtype=float)
                    current = np.asarray(point["position"], dtype=float)
                    if float(np.linalg.norm(current - last)) <= 1e-9:
                        continue
                right.append(point)
        runs.append(
            {
                "run_index": len(runs),
                "segment_indices": list(current_segments),
                "left": left,
                "right": right,
            }
        )
        current_segments = []

    for segment_index in range(segment_count):
        piece = pieces.get(segment_index)
        if piece is None or piece["failed"]:
            finish_run()
            continue
        current_segments.append(segment_index)
    finish_run()
    return runs


def _closest_segments(p1: np.ndarray, q1: np.ndarray, p2: np.ndarray, q2: np.ndarray) -> tuple[float, float, float, np.ndarray, np.ndarray]:
    d1 = q1 - p1
    d2 = q2 - p2
    r = p1 - p2
    a = float(np.dot(d1, d1))
    e = float(np.dot(d2, d2))
    f = float(np.dot(d2, r))
    eps = 1e-15
    if a <= eps and e <= eps:
        return float(np.linalg.norm(p1 - p2)), 0.0, 0.0, p1, p2
    if a <= eps:
        s = 0.0
        t = max(0.0, min(1.0, f / e))
    else:
        c = float(np.dot(d1, r))
        if e <= eps:
            t = 0.0
            s = max(0.0, min(1.0, -c / a))
        else:
            b = float(np.dot(d1, d2))
            denominator = a * e - b * b
            if denominator > eps:
                s = max(0.0, min(1.0, (b * f - c * e) / denominator))
            else:
                s = 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t = 0.0
                s = max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t = 1.0
                s = max(0.0, min(1.0, (b - c) / a))
    c1 = p1 + d1 * s
    c2 = p2 + d2 * t
    return float(np.linalg.norm(c1 - c2)), float(s), float(t), c1, c2


def _segments_cross_transversely(
    first: dict[str, Any], second: dict[str, Any], tolerance: float
) -> tuple[bool, float, np.ndarray]:
    d1 = first["p1"] - first["p0"]
    d2 = second["p1"] - second["p0"]
    length_product = float(np.linalg.norm(d1) * np.linalg.norm(d2))
    if length_product <= 1e-15:
        return False, float("inf"), np.zeros(3)
    # Offset polylines around a corner can run almost parallel and within the
    # numeric tolerance without intersecting. A true crossing has a
    # transversal angle and a non-zero coplanar component.
    cross_norm = float(np.linalg.norm(np.cross(d1, d2)))
    if cross_norm <= 0.08 * length_product:
        return False, float("inf"), np.zeros(3)
    distance, s, t, c1, c2 = _closest_segments(
        first["p0"], first["p1"], second["p0"], second["p1"]
    )
    if distance > tolerance or not (0.02 <= s <= 0.98 and 0.02 <= t <= 0.98):
        return False, distance, 0.5 * (c1 + c2)
    return True, distance, 0.5 * (c1 + c2)


def _boundary_edges(
    points: list[dict[str, Any]], side: str
) -> list[dict[str, Any]]:
    edges = []
    for index in range(len(points) - 1):
        p0 = points[index]
        p1 = points[index + 1]
        distance = float(
            np.linalg.norm(
                np.asarray(p1["position"], dtype=float)
                - np.asarray(p0["position"], dtype=float)
            )
        )
        if distance <= 1e-9:
            continue
        segment_indices = sorted(
            set(
                [int(p0["segment_index"])]
                + [int(v) for v in p0.get("join_segment_indices", [])]
                + [int(p1["segment_index"])]
                + [int(v) for v in p1.get("join_segment_indices", [])]
            )
        )
        edges.append(
            {
                "index": len(edges),
                "side": side,
                "p0": np.asarray(p0["position"], dtype=float),
                "p1": np.asarray(p1["position"], dtype=float),
                "segment_indices": segment_indices,
                "arc_start": float(p0["arc_length"]),
                "arc_end": float(p1["arc_length"]),
            }
        )
    return edges


def _detect_self_intersections(layer: dict[str, Any], tolerance: float) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for run in layer["boundary_runs"]:
        groups = [
            _boundary_edges(run["left"], "left"),
            _boundary_edges(run["right"], "right"),
        ]
        for group in groups:
            for i in range(len(group)):
                for j in range(i + 2, len(group)):
                    if group[i]["arc_start"] == group[j]["arc_start"]:
                        continue
                    crosses, distance, midpoint = _segments_cross_transversely(
                        group[i], group[j], tolerance
                    )
                    if crosses:
                        segment_indices = sorted(
                            set(group[i]["segment_indices"] + group[j]["segment_indices"])
                        )
                        key = (
                            tuple(segment_indices),
                            round(float(midpoint[0]), 5),
                            round(float(midpoint[1]), 5),
                            round(float(midpoint[2]), 5),
                            group[i]["side"],
                            group[j]["side"],
                        )
                        if key in seen:
                            continue
                        seen.add(key)
                        results.append(
                            {
                                "kind": "self_intersection",
                                "layer_id": layer["layer_id"],
                                "boundary_sides": [group[i]["side"], group[j]["side"]],
                                "segment_indices": segment_indices,
                                "segment_ids": [segment_id(v) for v in segment_indices],
                                "intersection": [float(v) for v in midpoint],
                                "distance": float(distance),
                                "arc_length_a": float(group[i]["arc_start"]),
                                "arc_length_b": float(group[j]["arc_start"]),
                            }
                        )
        left_edges = groups[0]
        right_edges = groups[1]
        for left_edge in left_edges:
            for right_edge in right_edges:
                crosses, distance, midpoint = _segments_cross_transversely(
                    left_edge, right_edge, tolerance
                )
                if crosses:
                    segment_indices = sorted(
                        set(left_edge["segment_indices"] + right_edge["segment_indices"])
                    )
                    key = (
                        tuple(segment_indices),
                        round(float(midpoint[0]), 5),
                        round(float(midpoint[1]), 5),
                        round(float(midpoint[2]), 5),
                        "left",
                        "right",
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    results.append(
                        {
                            "kind": "self_intersection",
                            "layer_id": layer["layer_id"],
                            "boundary_sides": ["left", "right"],
                            "segment_indices": segment_indices,
                            "segment_ids": [segment_id(v) for v in segment_indices],
                            "intersection": [float(v) for v in midpoint],
                            "distance": float(distance),
                            "arc_length_a": float(left_edge["arc_start"]),
                            "arc_length_b": float(right_edge["arc_start"]),
                        }
                    )
    return results


def _detect_width_jumps(
    layer: dict[str, Any], sample: ValidatedSample
) -> list[dict[str, Any]]:
    results = []
    pieces = {piece["segment_index"]: piece for piece in layer["segments"]}
    threshold = float(sample.detection_params["width_jump_threshold"])
    for segment_index in range(len(sample.connections) - 1):
        before = pieces.get(segment_index)
        after = pieces.get(segment_index + 1)
        if before is None or after is None or before["failed"] or after["failed"]:
            continue
        if not before["width_samples"] or not after["width_samples"]:
            continue
        before_width = float(before["width_samples"][-1]["actual_width"])
        after_width = float(after["width_samples"][0]["actual_width"])
        delta = abs(after_width - before_width)
        if delta > threshold:
            join_position = [
                0.5
                * (
                    float(before["left"][-1]["position"][axis])
                    + float(after["left"][0]["position"][axis])
                )
                for axis in range(3)
            ]
            results.append(
                {
                    "kind": "width_jump",
                    "layer_id": layer["layer_id"],
                    "path_segment_before": segment_index,
                    "path_segment_before_id": segment_id(segment_index),
                    "path_segment_after": segment_index + 1,
                    "path_segment_after_id": segment_id(segment_index + 1),
                    "region": after["region"],
                    "position": join_position,
                    "before_width": before_width,
                    "after_width": after_width,
                    "delta": delta,
                    "threshold": threshold,
                    "arc_length": float(before["arc_length_end"]),
                }
            )
    return results


def _merge_gap_intervals(
    intervals: list[tuple[float, float, str, list[int]]], *, layer_id: str
) -> list[dict[str, Any]]:
    if not intervals:
        return []
    sorted_intervals = sorted(intervals, key=lambda item: item[0])
    merged = [list(sorted_intervals[0])]
    for interval in sorted_intervals[1:]:
        current = merged[-1]
        if interval[0] <= float(current[1]) + 1e-8 and interval[2] == current[2]:
            current[1] = max(float(current[1]), interval[1])
            current[3] = sorted(set(current[3] + interval[3]))
        else:
            merged.append(list(interval))
    return [
        {
            "kind": "coverage_gap",
            "layer_id": layer_id,
            "reason": item[2],
            "arc_length_start": float(item[0]),
            "arc_length_end": float(item[1]),
            "arc_length": float(item[1] - item[0]),
            "segment_indices": item[3],
            "segment_ids": [segment_id(v) for v in item[3]],
        }
        for item in merged
    ]


def _detect_coverage_gaps(
    layer: dict[str, Any], sample: ValidatedSample
) -> list[dict[str, Any]]:
    intervals: list[tuple[float, float, str, list[int]]] = []
    min_ratio = float(sample.detection_params["coverage_min_ratio"])
    for piece in layer["segments"]:
        if piece["failed"]:
            intervals.append(
                (
                    float(piece.get("arc_length_start", 0.0)),
                    float(piece.get("arc_length_end", 0.0)),
                    "projection_failed",
                    [int(piece["segment_index"])],
                )
            )
            continue
        threshold = float(layer.get("design_width", 2.0 * layer["half_width"])) * min_ratio
        active_start = None
        active_end = None
        for width in piece["width_samples"]:
            invalid = (
                float(width["actual_width"]) < threshold
                or not bool(width["left_projected"])
                or not bool(width["right_projected"])
            )
            if invalid:
                if active_start is None:
                    active_start = float(width["arc_length"])
                active_end = float(width["arc_length"])
            elif active_start is not None:
                intervals.append(
                    (active_start, active_end, "insufficient_width", [piece["segment_index"]])
                )
                active_start = None
                active_end = None
        if active_start is not None:
            intervals.append(
                (active_start, active_end, "insufficient_width", [piece["segment_index"]])
            )
    return _merge_gap_intervals(intervals, layer_id=layer["layer_id"])


def _globalize_layer_geometry(layer: dict[str, Any]) -> None:
    vertices: list[dict[str, Any]] = []
    triangles: list[list[int]] = []
    for piece in layer["segments"]:
        base = len(vertices)
        vertices.extend(copy.deepcopy(piece["vertices"]))
        triangles.extend(
            [[base + int(a), base + int(b), base + int(c)] for a, b, c in piece["triangles"]]
        )
        piece["vertex_offset"] = base
    for join in layer["joins"]:
        base = len(vertices)
        vertices.extend(copy.deepcopy(join["vertices"]))
        triangles.extend(
            [[base + int(a), base + int(b), base + int(c)] for a, b, c in join["triangles"]]
        )
        join["vertex_offset"] = base
    layer["vertices"] = vertices
    layer["triangles"] = triangles


def build_stroke_geometry(
    sample: ValidatedSample,
    centerline: dict[str, Any],
    mesh: TriangleMesh,
    *,
    prior_stroke: dict[str, Any] | None = None,
    affected_segments: set[int] | None = None,
) -> dict[str, Any]:
    segment_count = len(centerline["segments"])
    profiles = _profile_map(sample)
    tolerance = float(centerline["projection_tolerance"])
    affected = set(range(segment_count)) if affected_segments is None else set(affected_segments)
    layers_out: list[dict[str, Any]] = []
    for layer in sample.layers:
        prior_layer = None
        if prior_stroke is not None:
            prior_layer = next(
                (
                    item
                    for item in prior_stroke.get("layers", [])
                    if item.get("layer_id") == layer["layer_id"]
                ),
                None,
            )
        prior_pieces = (
            {piece["segment_index"]: piece for piece in prior_layer["segments"]}
            if prior_layer is not None
            else {}
        )
        pieces: list[dict[str, Any]] = []
        for segment_index, centerline_segment in enumerate(centerline["segments"]):
            if segment_index not in affected and segment_index in prior_pieces:
                piece = copy.deepcopy(prior_pieces[segment_index])
                _attach_centerline_markers(piece, centerline_segment)
            else:
                piece = _build_segment_piece(
                    sample,
                    layer,
                    centerline_segment,
                    mesh,
                    profiles.get(segment_index),
                    tolerance,
                )
                _attach_centerline_markers(piece, centerline_segment)
            pieces.append(piece)

        prior_joins = (
            {join["before_segment_index"]: join for join in prior_layer.get("joins", [])}
            if prior_layer is not None
            else {}
        )
        joins: list[dict[str, Any]] = []
        for segment_index in range(segment_count - 1):
            join_needed = segment_index in affected or segment_index + 1 in affected
            if not join_needed and segment_index in prior_joins:
                joins.append(copy.deepcopy(prior_joins[segment_index]))
                continue
            join = _build_join(
                sample,
                layer,
                pieces[segment_index],
                pieces[segment_index + 1],
                mesh,
                tolerance,
            )
            if join is not None:
                joins.append(join)
        layer_out = {
            "layer_id": layer["layer_id"],
            "half_width": float(layer["half_width"]),
            "design_width": float(layer.get("design_width", 2.0 * layer["half_width"])),
            "color": layer.get("color"),
            "opacity": float(layer.get("opacity", 0.75)),
            "segments": pieces,
            "joins": joins,
            "boundary_runs": [],
            "vertices": [],
            "triangles": [],
        }
        _globalize_layer_geometry(layer_out)
        layer_out["boundary_runs"] = _assemble_boundary_runs(layer_out, segment_count)
        layers_out.append(layer_out)

    detections_self = []
    detections_jump = []
    detections_gap = []
    for layer in layers_out:
        detections_self.extend(
            _detect_self_intersections(
                layer, float(sample.detection_params["self_intersection_tolerance"])
            )
        )
        detections_jump.extend(_detect_width_jumps(layer, sample))
        detections_gap.extend(_detect_coverage_gaps(layer, sample))
    detections = detections_self + detections_jump + detections_gap
    for index, detection in enumerate(detections):
        detection["detection_index"] = index
    return {
        "layers": layers_out,
        "detections": detections,
        "failed_projection_segments": centerline["failed_projection_segments"],
        "affected_segments": sorted(affected),
        "incremental": prior_stroke is not None and affected_segments is not None,
    }
