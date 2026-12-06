from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

from .surface import BezierSurface


@dataclass
class BoundaryCurve:
    curve_id: str
    layer_id: str
    points_uv: np.ndarray
    declared_closed: bool
    valid: bool
    rejection_code: str | None = None
    rejection_reason: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def closed(self) -> bool:
        if len(self.points_uv) < 2:
            return False
        gap = float(np.linalg.norm(self.points_uv[0] - self.points_uv[-1]))
        return gap <= 1e-6

    def segments(self) -> np.ndarray:
        return np.stack([self.points_uv[:-1], self.points_uv[1:]], axis=1)


def _orientation(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    ab = b - a
    ac = c - a
    return float(ab[0] * ac[1] - ab[1] * ac[0])


def _on_segment(a: np.ndarray, b: np.ndarray, p: np.ndarray, tolerance: float) -> bool:
    if abs(_orientation(a, b, p)) > tolerance:
        return False
    return (
        min(a[0], b[0]) - tolerance <= p[0] <= max(a[0], b[0]) + tolerance
        and min(a[1], b[1]) - tolerance <= p[1] <= max(a[1], b[1]) + tolerance
    )


def _segments_intersect(p1: np.ndarray, p2: np.ndarray, q1: np.ndarray, q2: np.ndarray, tolerance: float) -> bool:
    o1 = _orientation(p1, p2, q1)
    o2 = _orientation(p1, p2, q2)
    o3 = _orientation(q1, q2, p1)
    o4 = _orientation(q1, q2, p2)
    if o1 * o2 < -tolerance and o3 * o4 < -tolerance:
        return True
    return (
        (abs(o1) <= tolerance and _on_segment(p1, p2, q1, tolerance))
        or (abs(o2) <= tolerance and _on_segment(p1, p2, q2, tolerance))
        or (abs(o3) <= tolerance and _on_segment(q1, q2, p1, tolerance))
        or (abs(o4) <= tolerance and _on_segment(q1, q2, p2, tolerance))
    )


def find_self_intersection(points: np.ndarray, tolerance: float) -> tuple[int, int] | None:
    segments = np.stack([points[:-1], points[1:]], axis=1)
    count = len(segments)
    for first in range(count):
        for second in range(first + 1, count):
            if second == first + 1:
                continue
            if first == 0 and second == count - 1:
                continue
            if _segments_intersect(
                segments[first, 0], segments[first, 1], segments[second, 0], segments[second, 1], tolerance
            ):
                return first, second
    return None


def parse_boundaries(raw: dict[str, Any], tolerances: dict[str, Any]) -> tuple[list[BoundaryCurve], list[dict[str, Any]]]:
    closure_tolerance = float(tolerances.get("closure_parameter", 1e-6))
    intersection_tolerance = float(tolerances.get("self_intersection_parameter", 1e-10))
    accepted: list[BoundaryCurve] = []
    rejected: list[dict[str, Any]] = []
    for item in raw.get("curves", raw.get("boundaries", [])):
        curve_id = str(item["curve_id"])
        layer_id = str(item["layer_id"])
        points = np.asarray(item["points_uv"], dtype=np.float64)
        declared_closed = bool(item.get("declared_closed", item.get("closed", True)))
        gap = float(np.linalg.norm(points[0] - points[-1])) if len(points) else float("inf")
        if not declared_closed:
            rejected.append(
                {
                    "curve_id": curve_id,
                    "layer_id": layer_id,
                    "code": "E_BOUNDARY_NOT_CLOSED",
                    "reason": "ply boundary is declared open; every accepted ply boundary must form a closed loop",
                    "endpoint_gap_parameter": gap,
                }
            )
            accepted.append(BoundaryCurve(curve_id, layer_id, points, declared_closed, False, "E_BOUNDARY_NOT_CLOSED"))
            continue
        if gap > closure_tolerance:
            rejected.append(
                {
                    "curve_id": curve_id,
                    "layer_id": layer_id,
                    "code": "E_BOUNDARY_NOT_CLOSED",
                    "reason": (
                        "declared closed boundary must store a repeated first/last closure point; "
                        f"endpoint gap is {gap:.5f} parameter units"
                    ),
                    "endpoint_gap_parameter": gap,
                    "start_uv": points[0].tolist(),
                    "end_uv": points[-1].tolist(),
                }
            )
            accepted.append(BoundaryCurve(curve_id, layer_id, points, declared_closed, False, "E_BOUNDARY_NOT_CLOSED"))
            continue
        intersection = find_self_intersection(points, intersection_tolerance)
        if intersection is not None:
            first, second = intersection
            rejected.append(
                {
                    "curve_id": curve_id,
                    "layer_id": layer_id,
                    "code": "E_BOUNDARY_SELF_INTERSECTION",
                    "reason": f"non-adjacent segments {first} and {second} intersect in parameter domain",
                    "segment_indices": [first, second],
                    "intersection_tolerance": intersection_tolerance,
                }
            )
            accepted.append(
                BoundaryCurve(curve_id, layer_id, points, declared_closed, False, "E_BOUNDARY_SELF_INTERSECTION")
            )
            continue
        accepted.append(BoundaryCurve(curve_id, layer_id, points, declared_closed, True))
    return accepted, rejected


def resample_polyline(points: np.ndarray, sample_count: int = 161) -> np.ndarray:
    if len(points) <= 1:
        return points.copy()
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    cumulative = np.concatenate([[0.0], np.cumsum(lengths)])
    positions = np.linspace(0.0, cumulative[-1], sample_count)
    source_index = np.searchsorted(cumulative, positions, side="right") - 1
    source_index = np.clip(source_index, 0, len(points) - 2)
    ratio = (positions - cumulative[source_index]) / np.maximum(
        cumulative[source_index + 1] - cumulative[source_index], 1e-30
    )
    return points[source_index] + ratio[:, None] * (points[source_index + 1] - points[source_index])


def _point_segment_distances(point: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> np.ndarray:
    directions = ends - starts
    denominator = np.einsum("ij,ij->i", directions, directions)
    numerators = np.einsum("ij,ij->i", point - starts, directions)
    ratios = np.zeros_like(denominator)
    valid = denominator > 1e-30
    ratios[valid] = numerators[valid] / denominator[valid]
    ratios = np.clip(ratios, 0.0, 1.0)
    closest = starts + ratios[:, None] * directions
    return np.linalg.norm(point - closest, axis=1)


class BoundarySet:
    def __init__(self, curves: Iterable[BoundaryCurve]):
        valid = [curve for curve in curves if curve.valid]
        self.curves = valid
        starts: list[np.ndarray] = []
        ends: list[np.ndarray] = []
        for curve in valid:
            segments = curve.segments()
            starts.extend(segments[:, 0])
            ends.extend(segments[:, 1])
        self.starts = np.asarray(starts, dtype=np.float64)
        self.ends = np.asarray(ends, dtype=np.float64)

    def distance_to_point(self, point: np.ndarray) -> float:
        if not len(self.starts):
            return float("inf")
        return float(np.min(_point_segment_distances(point, self.starts, self.ends)))

    def min_distance_samples(self, samples: np.ndarray) -> float:
        return min(self.distance_to_point(point) for point in samples)

    def passes_cell(self, u0: float, u1: float, v0: float, v1: float) -> list[str]:
        passing: list[str] = []
        for curve in self.curves:
            points = curve.points_uv
            if np.any(
                (points[:, 0] >= u0)
                & (points[:, 0] <= u1)
                & (points[:, 1] >= v0)
                & (points[:, 1] <= v1)
            ):
                passing.append(curve.curve_id)
                continue
            segments = curve.segments()
            for start, end in segments:
                if segment_intersects_rectangle(start, end, u0, u1, v0, v1):
                    passing.append(curve.curve_id)
                    break
        return sorted(passing)


def segment_intersects_rectangle(
    start: np.ndarray,
    end: np.ndarray,
    u0: float,
    u1: float,
    v0: float,
    v1: float,
) -> bool:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    t_enter = 0.0
    t_exit = 1.0
    for p, q in ((-dx, start[0] - u0), (dx, u1 - start[0]), (-dy, start[1] - v0), (dy, v1 - start[1])):
        if abs(p) < 1e-15:
            if q < 0.0:
                return False
            continue
        ratio = q / p
        if p < 0.0:
            t_enter = max(t_enter, ratio)
        else:
            t_exit = min(t_exit, ratio)
        if t_enter > t_exit:
            return False
    return True


def boundary_curve_report(
    parsed: list[BoundaryCurve],
    surface: BezierSurface,
    sample_count: int = 161,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    accepted_report: list[dict[str, Any]] = []
    rejected_report: list[dict[str, Any]] = []
    sample_rows: list[dict[str, Any]] = []
    for curve in parsed:
        if not curve.valid:
            reason = {
                "curve_id": curve.curve_id,
                "layer_id": curve.layer_id,
                "code": curve.rejection_code,
                "reason": curve.rejection_reason,
            }
            rejected_report.append(reason)
            continue
        sampled_uv = resample_polyline(curve.points_uv, sample_count)
        positions = surface.evaluate(sampled_uv)
        normals = surface.normals(sampled_uv)
        sampled_curve = [
            {"t": float(t), "u": float(uv[0]), "v": float(uv[1])}
            for t, uv in zip(np.linspace(0.0, 1.0, sample_count), sampled_uv)
        ]
        accepted_report.append(
            {
                "curve_id": curve.curve_id,
                "layer_id": curve.layer_id,
                "closed": curve.closed,
                "valid": True,
                "rejection_code": None,
                "rejection_reason": None,
                "segment_count": len(curve.points_uv) - 1,
                "parameter_points_uv": curve.points_uv.tolist(),
                "sampled_parameter_curve": sampled_curve,
                "real_space_points_mm": positions.tolist(),
                "real_space_normals": normals.tolist(),
            }
        )
        for index, (t, uv, position, normal) in enumerate(
            zip(np.linspace(0.0, 1.0, sample_count), sampled_uv, positions, normals)
        ):
            sample_rows.append(
                {
                    "curve_id": curve.curve_id,
                    "layer_id": curve.layer_id,
                    "sample_index": index,
                    "parameter_t": float(t),
                    "u": float(uv[0]),
                    "v": float(uv[1]),
                    "base_x_mm": float(position[0]),
                    "base_y_mm": float(position[1]),
                    "base_z_mm": float(position[2]),
                    "normal_x": float(normal[0]),
                    "normal_y": float(normal[1]),
                    "normal_z": float(normal[2]),
                }
            )
    return {
        "schema": "gsb-boundary-curves/v1",
        "accepted_curves": accepted_report,
        "rejected_curves": rejected_report,
    }, sample_rows
