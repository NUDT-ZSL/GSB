"""Clipping-plane validity judgement: AABB coarse filter then mesh cuts."""

from typing import Any

from .geometry import (
    Plane,
    bbox_dot_range,
    normalize_plane,
    plane_triangle_intersection,
    point_inside_mesh,
    polygon_area_3d,
    stitch_segments,
    vadd,
    vscale,
    vsub,
)
from .model import Hierarchy
from .state import OrgState

REASON_OUTSIDE_BBOX = "plane_outside_bbox"
REASON_GRAZING_BOUNDARY = "grazing_boundary"
REASON_TARGET_HIDDEN = "target_hidden"

REASON_TEXT = {
    REASON_OUTSIDE_BBOX: "平面整体偏出包围盒",
    REASON_GRAZING_BOUNDARY: "仅擦到边界",
    REASON_TARGET_HIDDEN: "目标被祖先隐藏不可见",
}

AREA_EPS = 1e-8


def _round_vec(point: tuple[float, float, float], digits: int = 6):
    return [round(float(c), digits) for c in point]


def plane_to_report(plane: Plane) -> dict[str, Any]:
    normal, offset = normalize_plane(plane)
    return {
        "normal": [round(c, 9) for c in normal],
        "offset": round(offset, 9),
        "equation": f"{normal[0]:.6f}*x + {normal[1]:.6f}*y + {normal[2]:.6f}*z = {offset:.6f}",
    }


def evaluate_clip(
    hier: Hierarchy,
    target_id: str,
    plane: Plane,
    states: dict[str, OrgState],
) -> dict[str, Any]:
    """Judge one enabled clipping plane against its target organ."""
    if target_id not in hier.organs:
        raise KeyError(target_id)
    organ = hier.organs[target_id]
    target_state = states[target_id]
    unit_normal, unit_offset = normalize_plane(plane)
    norm_plane: Plane = (unit_normal, unit_offset)

    # Stage 1: AABB / plane coarse screening across every organ.
    bbox_candidates: list[str] = []
    candidate_ranges: dict[str, dict[str, float]] = {}
    for oid, candidate in hier.organs.items():
        dot_min, dot_max = bbox_dot_range(candidate.bbox, unit_normal)
        span = max(dot_max - dot_min, 1e-12)
        tol = 1e-7 * max(1.0, span)
        candidate_ranges[oid] = {"dot_min": dot_min, "dot_max": dot_max}
        if dot_min - tol <= unit_offset <= dot_max + tol:
            bbox_candidates.append(oid)

    target_range = candidate_ranges[target_id]
    span = max(target_range["dot_max"] - target_range["dot_min"], 1e-12)
    bbox_tol = 1e-7 * max(1.0, span)
    bbox_intersects = (
        target_range["dot_min"] - bbox_tol
        <= unit_offset
        <= target_range["dot_max"] + bbox_tol
    )

    result: dict[str, Any] = {
        "target": target_id,
        "target_name": organ.name,
        "plane": plane_to_report(plane),
        "bbox_candidates": bbox_candidates,
        "target_bbox_dot_range": {
            "dot_min": round(target_range["dot_min"], 6),
            "dot_max": round(target_range["dot_max"], 6),
            "offset": round(unit_offset, 6),
        },
        "section_area": 0.0,
        "hit_triangle_count": 0,
        "sections": [],
        "status": "miss",
        "reason_code": None,
        "reason": None,
        "interior_cut": False,
        "visibility": {
            "visible": target_state.visible,
            "hidden_by": target_state.hidden_by,
            "hide_reason": target_state.hide_reason,
            "blocking_path": target_state.blocking_path,
        },
    }

    if not bbox_intersects:
        result["reason_code"] = REASON_OUTSIDE_BBOX
        result["reason"] = REASON_TEXT[REASON_OUTSIDE_BBOX]
        gap = (
            target_range["dot_min"] - unit_offset
            if unit_offset < target_range["dot_min"]
            else unit_offset - target_range["dot_max"]
        )
        result["miss_detail"] = {
            "gap_along_normal": round(gap, 6),
            "direction": "negative_normal"
            if unit_offset < target_range["dot_min"]
            else "positive_normal",
        }
        return result

    # Stage 2: triangle-mesh / plane intersection for the target.
    segments: list[tuple] = []
    coplanar_loops: list[list] = []
    hit_triangles = 0
    for tri in organ.mesh:
        points, coplanar = plane_triangle_intersection(tri, norm_plane)
        if coplanar:
            hit_triangles += 1
            coplanar_loops.append(points)
        elif len(points) >= 2:
            hit_triangles += 1
            segments.append((points[0], points[1]))

    loops = stitch_segments(segments)
    loops.extend(coplanar_loops)

    section_records: list[dict[str, Any]] = []
    total_area = 0.0
    interior_cut = False
    delta = 1e-3 * max(
        organ.bbox[1][i] - organ.bbox[0][i] for i in range(3)
    )
    delta = max(delta, 1e-4)
    for loop in loops:
        area = polygon_area_3d(loop)
        total_area += area
        section_records.append(
            {
                "points": [_round_vec(p) for p in loop],
                "area": round(area, 8),
                "vertex_count": len(loop),
            }
        )
        centroid = (
            sum((p[0] for p in loop), 0.0) / len(loop),
            sum((p[1] for p in loop), 0.0) / len(loop),
            sum((p[2] for p in loop), 0.0) / len(loop),
        )
        probe_plus = vadd(centroid, vscale(unit_normal, delta))
        probe_minus = vsub(centroid, vscale(unit_normal, delta))
        if (
            point_inside_mesh(probe_plus, organ.mesh)
            and point_inside_mesh(probe_minus, organ.mesh)
        ):
            interior_cut = True

    result["section_area"] = round(total_area, 8)
    result["hit_triangle_count"] = hit_triangles
    result["sections"] = section_records
    result["interior_cut"] = interior_cut

    # Reason precedence: an invisible target can never be a valid cut target
    # for the classroom demonstration, even if the plane crosses geometry.
    if not target_state.visible:
        result["reason_code"] = REASON_TARGET_HIDDEN
        result["reason"] = REASON_TEXT[REASON_TARGET_HIDDEN]
        result["status"] = "miss"
        return result

    if total_area <= AREA_EPS or not interior_cut:
        result["reason_code"] = REASON_GRAZING_BOUNDARY
        result["reason"] = REASON_TEXT[REASON_GRAZING_BOUNDARY]
        result["status"] = "miss"
        result["miss_detail"] = {
            "section_area": round(total_area, 8),
            "interior_cut": interior_cut,
            "note": "截面面积为零或截面未进入器官实体内部",
        }
        return result

    result["status"] = "hit"
    result["reason_code"] = None
    result["reason"] = "剖切有效，得到非零内部截面"
    return result
