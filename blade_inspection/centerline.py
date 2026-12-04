from __future__ import annotations

import math
from typing import Any

import numpy as np

from .errors import segment_id
from .mesh import Projection, TriangleMesh
from .schema import ValidatedSample


def _unit(vector: np.ndarray, fallback: np.ndarray | None = None) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    if length <= 1e-12:
        if fallback is None:
            return np.zeros(3, dtype=float)
        return np.asarray(fallback, dtype=float)
    return np.asarray(vector, dtype=float) / length


def _point_line_distance(point: np.ndarray, start: np.ndarray, end: np.ndarray) -> float:
    direction = end - start
    length = float(np.linalg.norm(direction))
    if length <= 1e-12:
        return float(np.linalg.norm(point - start))
    return float(np.linalg.norm(np.cross(direction, point - start)) / length)


def _project_segment(
    mesh: TriangleMesh,
    query_start: np.ndarray,
    query_end: np.ndarray,
    proj_start: Projection,
    proj_end: Projection,
    *,
    max_step: float,
    curvature_tolerance: float,
    max_depth: int,
    tolerance: float,
) -> tuple[list[Projection], bool, str | None]:
    projections: list[Projection] = [proj_start]
    failed = (not proj_start.projected) or (not proj_end.projected)
    reason_parts = []
    if not proj_start.projected:
        reason_parts.append("start endpoint is farther from the deformed surface than tolerance")
    if not proj_end.projected:
        reason_parts.append("end endpoint is farther from the deformed surface than tolerance")

    def walk(
        qa: np.ndarray,
        qb: np.ndarray,
        pa: Projection,
        pb: Projection,
        depth: int,
    ) -> None:
        nonlocal failed
        chord = float(np.linalg.norm(pb.position - pa.position))
        midpoint_query = 0.5 * (qa + qb)
        midpoint_projection = mesh.project_if_close(midpoint_query, tolerance)
        sagitta = _point_line_distance(midpoint_projection.position, pa.position, pb.position)
        should_split = chord > max_step or sagitta > curvature_tolerance
        if not midpoint_projection.projected:
            failed = True
            reason_parts.append("an interior sample is farther from the deformed surface than tolerance")
        if depth >= max_depth or not should_split:
            projections.append(pb)
            return
        walk(qa, midpoint_query, pa, midpoint_projection, depth + 1)
        projections[-1] = midpoint_projection
        walk(midpoint_query, qb, midpoint_projection, pb, depth + 1)

    walk(query_start, query_end, proj_start, proj_end, 0)
    # A nearest-point test at the chord midpoint is also the failure test for
    # segments that are too short to trigger a subdivision.
    if not failed and np.linalg.norm(query_start - query_end) > 1e-12:
        midpoint = mesh.project_if_close(0.5 * (query_start + query_end), tolerance)
        if not midpoint.projected:
            failed = True
            reason_parts.append("an interior sample is farther from the deformed surface than tolerance")
    reason = "; ".join(sorted(set(reason_parts))) if failed else None
    return projections, failed, reason


def _build_local_samples(
    projections: list[Projection],
    *,
    segment_index: int,
    region: str,
    global_arc_start: float,
    failed: bool,
    failure_reason: str | None,
) -> tuple[list[dict[str, Any]], float, int]:
    count = len(projections)
    positions = np.vstack([projection.position for projection in projections])
    local_arcs = np.zeros(count, dtype=float)
    for index in range(1, count):
        local_arcs[index] = local_arcs[index - 1] + float(
            np.linalg.norm(positions[index] - positions[index - 1])
        )

    tangents = np.zeros_like(positions)
    corrections = 0
    previous_tangent = np.zeros(3, dtype=float)
    for index in range(count):
        if index == 0:
            direction = positions[min(1, count - 1)] - positions[0]
        elif index == count - 1:
            direction = positions[index] - positions[index - 1]
        else:
            direction = positions[index + 1] - positions[index - 1]
        tangent = _unit(direction, previous_tangent)
        if previous_tangent is not None and np.linalg.norm(previous_tangent) > 0:
            if float(np.dot(tangent, previous_tangent)) < 0.0:
                tangent = previous_tangent
                corrections += 1
        tangents[index] = tangent
        previous_tangent = tangent

    samples: list[dict[str, Any]] = []
    previous_left = np.zeros(3, dtype=float)
    for index, (projection, tangent, local_arc) in enumerate(
        zip(projections, tangents, local_arcs)
    ):
        normal = projection.normal - np.dot(projection.normal, tangent) * tangent
        normal = _unit(normal, projection.normal)
        left = np.cross(normal, tangent)
        left = _unit(left)
        if np.linalg.norm(previous_left) > 0 and float(np.dot(left, previous_left)) < 0.0:
            left = -left
        previous_left = left
        samples.append(
            {
                "local_index": index,
                "position": [float(v) for v in projection.position],
                "arc_length_local": float(local_arc),
                "arc_length": float(global_arc_start + local_arc),
                "tangent": [float(v) for v in tangent],
                "normal": [float(v) for v in normal],
                "left": [float(v) for v in left],
                "triangle_index": int(projection.triangle_index),
                "barycentric": [float(v) for v in projection.barycentric],
                "projection_distance": float(projection.distance),
                "projected": bool(projection.projected),
                "path_segment_index": segment_index,
                "path_segment_id": segment_id(segment_index),
                "region": region,
            }
        )
    return samples, float(local_arcs[-1]) if count else 0.0, corrections


def build_centerline(
    sample: ValidatedSample,
    mesh: TriangleMesh,
    *,
    max_step: float = 0.12,
    curvature_tolerance: float = 0.008,
    max_projection_depth: int = 8,
    projection_tolerance: float | None = None,
) -> dict[str, Any]:
    if projection_tolerance is None:
        projection_tolerance = (
            sample.analysis_params["projection_tolerance_ratio"] * mesh.diagonal
        )
    by_index = {value: position for position, value in enumerate(sample.point_indices)}
    endpoint_projections: dict[int, Projection] = {}
    endpoint_queries: dict[int, np.ndarray] = {}
    for index, position in zip(sample.point_indices, sample.point_positions):
        endpoint_queries[index] = np.asarray(position, dtype=float)
        endpoint_projections[index] = mesh.project_if_close(
            endpoint_queries[index], float(projection_tolerance)
        )

    segments: list[dict[str, Any]] = []
    total_arc = 0.0
    total_corrections = 0
    for segment_index, (start_index, end_index) in enumerate(sample.connections):
        region = sample.segment_regions[segment_index]
        start_query = endpoint_queries[start_index]
        end_query = endpoint_queries[end_index]
        proj_start = endpoint_projections[start_index]
        proj_end = endpoint_projections[end_index]
        projections, failed, failure_reason = _project_segment(
            mesh,
            start_query,
            end_query,
            proj_start,
            proj_end,
            max_step=max_step,
            curvature_tolerance=curvature_tolerance,
            max_depth=max_projection_depth,
            tolerance=float(projection_tolerance),
        )
        local_samples, length, corrections = _build_local_samples(
            projections,
            segment_index=segment_index,
            region=region,
            global_arc_start=total_arc,
            failed=failed,
            failure_reason=failure_reason,
        )
        if local_samples:
            local_samples[0]["path_point_index"] = int(start_index)
            local_samples[-1]["path_point_index"] = int(end_index)
        total_corrections += corrections
        segments.append(
            {
                "segment_index": segment_index,
                "segment_id": segment_id(segment_index),
                "start_path_point_index": int(start_index),
                "end_path_point_index": int(end_index),
                "region": region,
                "arc_length_start": float(total_arc),
                "arc_length_end": float(total_arc + length),
                "arc_length": float(length),
                "failed_projection": bool(failed),
                "failure_reason": failure_reason,
                "direction_flip_corrections": int(corrections),
                "start_position": [float(v) for v in proj_start.position],
                "end_position": [float(v) for v in proj_end.position],
                "start_path_point_index": int(start_index),
                "end_path_point_index": int(end_index),
                "start_tangent": local_samples[0]["tangent"] if local_samples else None,
                "end_tangent": local_samples[-1]["tangent"] if local_samples else None,
                "samples": local_samples,
            }
        )
        total_arc += length

    failed_segments = [
        {
            "segment_index": segment["segment_index"],
            "segment_id": segment["segment_id"],
            "region": segment["region"],
            "arc_length_start": segment["arc_length_start"],
            "arc_length_end": segment["arc_length_end"],
            "reason": segment["failure_reason"],
        }
        for segment in segments
        if segment["failed_projection"]
    ]
    return {
        "samples": [
            sample_record
            for segment in segments
            for sample_record in segment["samples"]
        ],
        "segments": segments,
        "total_arc_length": float(total_arc),
        "failed_projection_segments": failed_segments,
        "direction_flip_corrections": int(total_corrections),
        "projection_tolerance": float(projection_tolerance),
        "parameters": {
            "max_step": float(max_step),
            "curvature_tolerance": float(curvature_tolerance),
            "max_projection_depth": int(max_projection_depth),
        },
    }
