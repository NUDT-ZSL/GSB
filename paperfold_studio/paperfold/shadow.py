"""Requirement-6 light-screen orthogonal projection and shadow inspection.

Pipeline:
  3D folded vertices -> plane (u, v) coordinates -> pixel coordinates ->
  vectorized triangle rasterization -> mask analysis (connected components,
  closed boundary loops, holes/notch gaps, distortion-diff gaps) ->
  metal lamp-stand occluder footprint and occluded contour segments ->
  PNG/PGM/SVG artifacts.

A second, deliberately simple pure-Python rasterizer (``rasterize_manual``)
uses the same pixel-center convention but an independent implementation and
is used by the acceptance check to verify "hand-computed orthogonal
projection pixels".
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import write_pgm_mask, write_png_gray, write_png_rgb
from .kinematics import FoldPose
from .topology import Topology


# ---------------------------------------------------------------------------
# Screen plane mapping
# ---------------------------------------------------------------------------

@dataclass
class ScreenView:
    screen: dict[str, Any]
    origin: np.ndarray
    u: np.ndarray
    v: np.ndarray
    normal: np.ndarray
    width_px: int
    height_px: int
    view_width_mm: float
    view_height_mm: float
    center_u_mm: float
    center_v_mm: float

    @classmethod
    def from_dict(cls, screen: dict[str, Any]) -> "ScreenView":
        u = np.asarray(screen["u"], dtype=np.float64)
        v = np.asarray(screen["v"], dtype=np.float64)
        u /= np.linalg.norm(u)
        v /= np.linalg.norm(v)
        normal = np.asarray(screen.get("normal", np.cross(u, v)), dtype=np.float64)
        normal /= np.linalg.norm(normal)
        return cls(
            screen=screen,
            origin=np.asarray(screen.get("origin_mm", [0.0, 0.0, 0.0]), dtype=np.float64),
            u=u,
            v=v,
            normal=normal,
            width_px=int(screen["pixel_width"]),
            height_px=int(screen["pixel_height"]),
            view_width_mm=float(screen["view_width_mm"]),
            view_height_mm=float(screen["view_height_mm"]),
            center_u_mm=float(screen.get("center_u_mm", 0.0)),
            center_v_mm=float(screen.get("center_v_mm", 0.0)),
        )

    def project_uv(self, points: np.ndarray) -> np.ndarray:
        pts = np.asarray(points, dtype=np.float64)
        if pts.ndim == 1:
            pts = pts[None, :]
        relative = pts - self.origin
        return np.stack(
            [relative @ self.u, relative @ self.v], axis=1
        )

    def uv_to_pixel(self, uv: np.ndarray) -> np.ndarray:
        uv = np.asarray(uv, dtype=np.float64)
        if uv.ndim == 1:
            uv = uv[None, :]
        u_min = self.center_u_mm - self.view_width_mm / 2.0
        v_min = self.center_v_mm - self.view_height_mm / 2.0
        x_px = (uv[:, 0] - u_min) / self.view_width_mm * self.width_px
        y_px = (
            self.height_px
            - (uv[:, 1] - v_min) / self.view_height_mm * self.height_px
        )
        return np.stack([x_px, y_px], axis=1)

    def project_to_pixel(self, points: np.ndarray) -> np.ndarray:
        return self.uv_to_pixel(self.project_uv(points))

    def pixel_center_grids(self) -> tuple[np.ndarray, np.ndarray]:
        xs = np.arange(self.width_px, dtype=np.float64) + 0.5
        ys = np.arange(self.height_px, dtype=np.float64) + 0.5
        return np.meshgrid(xs, ys)  # XX shape (H, W), YY shape (H, W)


def fit_screen_center(
    screen: dict[str, Any], points: np.ndarray, padding_mm: float = 18.0
) -> dict[str, Any]:
    """Fill missing view center from projected bounds with padding."""
    view = ScreenView.from_dict({**screen, "center_u_mm": 0.0, "center_v_mm": 0.0})
    uv = view.project_uv(points)
    center_u = float((uv[:, 0].min() + uv[:, 0].max()) / 2.0)
    center_v = float((uv[:, 1].min() + uv[:, 1].max()) / 2.0)
    width = max(float(screen["view_width_mm"]), float(np.ptp(uv[:, 0])) + 2 * padding_mm)
    height = max(float(screen["view_height_mm"]), float(np.ptp(uv[:, 1])) + 2 * padding_mm)
    updated = dict(screen)
    updated["center_u_mm"] = center_u
    updated["center_v_mm"] = center_v
    updated["view_width_mm"] = width
    updated["view_height_mm"] = height
    return updated


# ---------------------------------------------------------------------------
# Rasterizers
# ---------------------------------------------------------------------------

_CROSS_EPS = 1e-7


def _cross_signs(
    px: np.ndarray,
    py: np.ndarray,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    cx: float,
    cy: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    d1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
    d2 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
    d3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
    return d1, d2, d3


def rasterize_triangles(
    triangles_px: list[np.ndarray], width: int, height: int
) -> np.ndarray:
    """Vectorized pixel-center triangle coverage (bool HxW)."""
    xx, yy = np.meshgrid(
        np.arange(width, dtype=np.float64) + 0.5,
        np.arange(height, dtype=np.float64) + 0.5,
    )
    mask = np.zeros((height, width), dtype=bool)
    eps = _CROSS_EPS
    for triangle in triangles_px:
        a, b, c = (float(triangle[0, 0]), float(triangle[0, 1])), (
            float(triangle[1, 0]),
            float(triangle[1, 1]),
        ), (float(triangle[2, 0]), float(triangle[2, 1]))
        d1, d2, d3 = _cross_signs(xx, yy, a[0], a[1], b[0], b[1], c[0], c[1])
        inside_pos = (d1 >= -eps) & (d2 >= -eps) & (d3 >= -eps)
        inside_neg = (d1 <= eps) & (d2 <= eps) & (d3 <= eps)
        mask |= inside_pos | inside_neg
    return mask


def rasterize_manual(
    triangles_px: list[np.ndarray], width: int, height: int
) -> np.ndarray:
    """Independent pure-Python point-in-triangle rasterizer.

    Uses the same pixel-center convention as :func:`rasterize_triangles`
    but a separate straightforward half-plane implementation.
    """
    mask = np.zeros((height, width), dtype=bool)
    eps = _CROSS_EPS
    for triangle in triangles_px:
        ax, ay = float(triangle[0, 0]), float(triangle[0, 1])
        bx, by = float(triangle[1, 0]), float(triangle[1, 1])
        cx, cy = float(triangle[2, 0]), float(triangle[2, 1])
        for row in range(height):
            py = row + 0.5
            for col in range(width):
                px = col + 0.5
                d1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
                d2 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
                d3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
                if (d1 >= -eps and d2 >= -eps and d3 >= -eps) or (
                    d1 <= eps and d2 <= eps and d3 <= eps
                ):
                    mask[row, col] = True
    return mask


def projected_facet_triangles(
    topology: Topology, pose: FoldPose, view: ScreenView
) -> list[np.ndarray]:
    triangles: list[np.ndarray] = []
    for facet_id in topology.facet_ids:
        triangles.append(view.project_to_pixel(pose.facet_triangle(facet_id)))
    return triangles


def render_shadow_mask(
    topology: Topology, pose: FoldPose, screen: dict[str, Any]
) -> tuple[np.ndarray, ScreenView, list[np.ndarray]]:
    view = ScreenView.from_dict(screen)
    triangles_px = projected_facet_triangles(topology, pose, view)
    mask = rasterize_triangles(triangles_px, view.width_px, view.height_px)
    return mask, view, triangles_px


# ---------------------------------------------------------------------------
# Mask analysis: components, loops, gaps
# ---------------------------------------------------------------------------

_NEIGHBORS_8 = (
    (-1, -1), (-1, 0), (-1, 1),
    (0, -1),           (0, 1),
    (1, -1),  (1, 0),  (1, 1),
)
_NEIGHBORS_4 = ((-1, 0), (1, 0), (0, -1), (0, 1))


def label_components(mask: np.ndarray, connectivity: int = 8) -> tuple[np.ndarray, list[dict[str, Any]]]:
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    offsets = _NEIGHBORS_8 if connectivity == 8 else _NEIGHBORS_4
    stats: list[dict[str, Any]] = []
    component_id = 0
    for start_row in range(height):
        for start_col in range(width):
            if not mask[start_row, start_col] or labels[start_row, start_col] != 0:
                continue
            component_id += 1
            stack = [(start_row, start_col)]
            labels[start_row, start_col] = component_id
            min_col = max_col = start_col
            min_row = max_row = start_row
            area = 0
            sum_x = 0
            sum_y = 0
            while stack:
                row, col = stack.pop()
                area += 1
                sum_x += col
                sum_y += row
                if col < min_col:
                    min_col = col
                if col > max_col:
                    max_col = col
                if row < min_row:
                    min_row = row
                if row > max_row:
                    max_row = row
                for drow, dcol in offsets:
                    nrow, ncol = row + drow, col + dcol
                    if (
                        0 <= nrow < height
                        and 0 <= ncol < width
                        and mask[nrow, ncol]
                        and labels[nrow, ncol] == 0
                    ):
                        labels[nrow, ncol] = component_id
                        stack.append((nrow, ncol))
            touches_border = (
                min_row == 0 or max_row == height - 1 or min_col == 0 or max_col == width - 1
            )
            stats.append(
                {
                    "component_id": component_id,
                    "area_px": area,
                    "bbox_px": [int(min_col), int(min_row), int(max_col), int(max_row)],
                    "centroid_px": [round(sum_x / area, 3), round(sum_y / area, 3)],
                    "touches_border": bool(touches_border),
                }
            )
    stats.sort(key=lambda item: (-item["area_px"], item["component_id"]))
    for rank, item in enumerate(stats, start=1):
        item["rank"] = rank
    return labels, stats


def _convex_hull(points: list[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted(set(points))
    if len(ordered) <= 2:
        return ordered

    def cross_o(o: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> int:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[int, int]] = []
    for point in ordered:
        while len(lower) >= 2 and cross_o(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[int, int]] = []
    for point in reversed(ordered):
        while len(upper) >= 2 and cross_o(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def trace_boundary_loops(mask: np.ndarray) -> list[dict[str, Any]]:
    """Trace closed boundary loops along pixel-cell corner grid edges."""
    height, width = mask.shape
    adjacency: dict[tuple[int, int], list[tuple[int, int]]] = {}
    edge_set: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    def add_edge(a: tuple[int, int], b: tuple[int, int]) -> None:
        key = (a, b) if a <= b else (b, a)
        if key in edge_set:
            return
        edge_set.add(key)
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)

    for row in range(height):
        for col in range(width):
            if not mask[row, col]:
                continue
            tl = (col, row)
            tr = (col + 1, row)
            br = (col + 1, row + 1)
            bl = (col, row + 1)
            if row == 0 or not mask[row - 1, col]:
                add_edge(tl, tr)
            if row == height - 1 or not mask[row + 1, col]:
                add_edge(bl, br)
            if col == 0 or not mask[row, col - 1]:
                add_edge(tl, bl)
            if col == width - 1 or not mask[row, col + 1]:
                add_edge(tr, br)

    used: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    loops: list[dict[str, Any]] = []
    for first_edge in sorted(edge_set):
        if first_edge in used:
            continue
        start_a, start_b = first_edge
        if start_a > start_b:
            start_a, start_b = start_b, start_a
        loop_points = [start_a, start_b]
        prev = start_a
        current = start_b
        used.add((start_a, start_b))
        closed = False
        for _ in range(len(edge_set) + 4):
            candidates = [
                neighbor
                for neighbor in adjacency.get(current, [])
                if tuple(sorted((current, neighbor))) not in used
            ]
            if not candidates:
                break
            if len(candidates) == 1:
                nxt = candidates[0]
            else:
                incoming = (current[0] - prev[0], current[1] - prev[1])

                def straightness(neighbor: tuple[int, int]) -> float:
                    outgoing = (neighbor[0] - current[0], neighbor[1] - current[1])
                    norm_in = math.hypot(*incoming) or 1.0
                    norm_out = math.hypot(*outgoing) or 1.0
                    return (incoming[0] * outgoing[0] + incoming[1] * outgoing[1]) / (
                        norm_in * norm_out
                    )

                nxt = max(candidates, key=lambda item: (straightness(item), -item[0], -item[1]))
            used.add(tuple(sorted((current, nxt))))
            prev, current = current, nxt
            if current == start_a:
                closed = True
                break
            loop_points.append(current)

        xs = [point[0] for point in loop_points]
        ys = [point[1] for point in loop_points]
        area2 = 0
        for index in range(len(loop_points)):
            x0, y0 = loop_points[index]
            x1, y1 = loop_points[(index + 1) % len(loop_points)]
            area2 += x0 * y1 - x1 * y0
        polygon_area = abs(area2) / 2.0
        centroid_x = sum(xs) / len(xs)
        centroid_y = sum(ys) / len(ys)
        sample_row = min(height - 1, max(0, int(round(centroid_y))))
        sample_col = min(width - 1, max(0, int(round(centroid_x))))
        is_hole_interior = not bool(mask[sample_row, sample_col])
        loops.append(
            {
                "loop_id": f"LOOP_{len(loops) + 1:02d}",
                "loop_type": "hole" if is_hole_interior else "outer",
                "closed": bool(closed),
                "edge_count": len(loop_points),
                "area_px2": round(polygon_area, 3),
                "bbox_px": [min(xs), min(ys), max(xs), max(ys)],
                "centroid_px": [round(centroid_x, 3), round(centroid_y, 3)],
                "contour_points_px": [[int(x), int(y)] for x, y in loop_points],
            }
        )
    loops.sort(key=lambda item: (item["loop_type"] != "outer", -item["area_px2"]))
    for rank, loop in enumerate(loops, start=1):
        loop["loop_index"] = rank
    return loops


def diff_gap_regions(
    solved_mask: np.ndarray,
    reference_mask: np.ndarray,
    *,
    min_area_px: int = 4,
) -> list[dict[str, Any]]:
    missing = reference_mask & ~solved_mask
    labels, stats = label_components(missing, connectivity=4)
    gaps: list[dict[str, Any]] = []
    for stat in stats:
        if stat["area_px"] < min_area_px:
            continue
        rows, cols = np.where(labels == stat["component_id"])
        coordinates = [[int(col), int(row)] for row, col in zip(rows, cols)]
        min_col, min_row, max_col, max_row = stat["bbox_px"]
        gaps.append(
            {
                "gap_id": f"GAP_DISTORT_{len(gaps) + 1:02d}",
                "kind": "distortion_missing",
                "area_px": stat["area_px"],
                "bbox_px": stat["bbox_px"],
                "gap_width_px": float(max_col - min_col + 1),
                "gap_height_px": float(max_row - min_row + 1),
                "centroid_px": stat["centroid_px"],
                "pixel_coordinates": coordinates[:64],
                "pixel_coordinate_count": len(coordinates),
            }
        )
    gaps.sort(key=lambda item: (-item["area_px"], item["gap_id"]))
    return gaps


def hull_deficit_gaps(
    mask: np.ndarray,
    loops: list[dict[str, Any]],
    bg_labels: np.ndarray,
    bg_components: list[dict[str, Any]],
    *,
    min_area_px: int = 6,
) -> list[dict[str, Any]]:
    """Detect open notches as connected convex-hull deficit regions.

    A deficit pixel lies inside the convex hull of the traced outer contour
    but outside the foreground mask.  Components that overlap an enclosed
    background component are holes (reported separately); the remaining
    components are open contour gaps/notches with pixel coordinates and
    width/height measurements.
    """
    height, width = mask.shape
    outer_points: list[tuple[int, int]] = []
    for loop in loops:
        if loop["loop_type"] == "outer":
            outer_points.extend(tuple(point) for point in loop["contour_points_px"])
    if len(outer_points) < 3:
        return []
    hull = _convex_hull(outer_points)
    hull_polygon = np.asarray(hull, dtype=np.float64)
    hull_mask = rasterize_polygon(hull_polygon, width, height)
    deficit = hull_mask & ~mask
    _labels, stats = label_components(deficit, connectivity=4)
    enclosed_bg_ids = {
        component["component_id"]
        for component in bg_components
        if not component["touches_border"]
    }
    gaps: list[dict[str, Any]] = []
    for stat in stats:
        area = int(stat["area_px"])
        if area < min_area_px:
            continue
        component_id = stat["component_id"]
        rows, cols = np.where(_labels == component_id)
        bg_here = bg_labels[rows, cols]
        if bool(np.isin(bg_here, list(enclosed_bg_ids)).any()):
            continue  # enclosed perforation -> closed_hole record
        min_col, min_row, max_col, max_row = stat["bbox_px"]
        coordinates = [[int(col), int(row)] for row, col in zip(rows, cols)]
        centroid = [float(stat["centroid_px"][0]), float(stat["centroid_px"][1])]
        gaps.append(
            {
                "gap_id": f"GAP_NOTCH_{len(gaps) + 1:02d}",
                "kind": "contour_notch",
                "area_px": area,
                "bbox_px": stat["bbox_px"],
                "gap_width_px": float(max_col - min_col + 1),
                "gap_height_px": float(max_row - min_row + 1),
                "centroid_px": [round(centroid[0], 3), round(centroid[1], 3)],
                "deepest_point_px": [int(round(centroid[0])), int(round(centroid[1]))],
                "pixel_coordinates": coordinates[:64],
                "pixel_coordinate_count": len(coordinates),
            }
        )
    gaps.sort(key=lambda item: (-item["area_px"], item["gap_id"]))
    for index, gap in enumerate(gaps, start=1):
        gap["gap_id"] = f"GAP_NOTCH_{index:02d}"
    return gaps


def analyze_shadow_mask(
    mask: np.ndarray,
    *,
    notch_min_depth_px: float = 2.5,
) -> dict[str, Any]:
    labels, components = label_components(mask, connectivity=8)
    bg_labels, bg_components = label_components(~mask, connectivity=4)
    holes = [
        component
        for component in bg_components
        if not component["touches_border"] and component["area_px"] >= 2
    ]
    loops = trace_boundary_loops(mask)
    notch_gaps = hull_deficit_gaps(
        mask, loops, bg_labels, bg_components, min_area_px=max(6, int(notch_min_depth_px * 2))
    )
    hole_gaps: list[dict[str, Any]] = []
    for hole in holes:
        min_col, min_row, max_col, max_row = hole["bbox_px"]
        rows, cols = np.where(bg_labels == hole["component_id"])
        boundary_coords: list[list[int]] = []
        for row, col in zip(rows, cols):
            for drow, dcol in _NEIGHBORS_4:
                nrow, ncol = row + drow, col + dcol
                if 0 <= nrow < mask.shape[0] and 0 <= ncol < mask.shape[1] and mask[nrow, ncol]:
                    boundary_coords.append([int(col), int(row)])
                    break
        hole_gaps.append(
            {
                "gap_id": f"GAP_HOLE_{len(hole_gaps) + 1:02d}",
                "kind": "closed_hole",
                "area_px": hole["area_px"],
                "bbox_px": hole["bbox_px"],
                "gap_width_px": float(max_col - min_col + 1),
                "gap_height_px": float(max_row - min_row + 1),
                "centroid_px": hole["centroid_px"],
                "pixel_coordinates": boundary_coords[:64],
                "pixel_coordinate_count": len(boundary_coords),
            }
        )
    gaps = hole_gaps + notch_gaps
    gaps.sort(key=lambda item: (item["kind"] != "closed_hole", -item.get("gap_width_px", 0)))
    return {
        "width_px": int(mask.shape[1]),
        "height_px": int(mask.shape[0]),
        "foreground_pixel_count": int(mask.sum()),
        "foreground_component_count": len(components),
        "foreground_components": components,
        "closed_loop_count": len(loops),
        "loops": loops,
        "hole_count": len(holes),
        "holes": holes,
        "gaps": gaps,
    }


# ---------------------------------------------------------------------------
# Occluders (metal lamp stand)
# ---------------------------------------------------------------------------

def _convex_hull_points(points: np.ndarray) -> list[np.ndarray]:
    ordered = sorted({(float(p[0]), float(p[1])) for p in points})
    if len(ordered) <= 2:
        return [np.array(point, dtype=np.float64) for point in ordered]

    def cross_o(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for point in ordered:
        while len(lower) >= 2 and cross_o(lower[-2], lower[-1], point) <= 1e-9:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(ordered):
        while len(upper) >= 2 and cross_o(upper[-2], upper[-1], point) <= 1e-9:
            upper.pop()
        upper.append(point)
    hull = lower[:-1] + upper[:-1]
    return [np.array(point, dtype=np.float64) for point in hull]


def occluder_polygon_px(occluder: dict[str, Any], view: ScreenView) -> np.ndarray:
    kind = occluder.get("kind", "box")
    center = np.asarray(occluder["center_mm"], dtype=np.float64)
    if kind == "box":
        size = np.asarray(occluder["size_mm"], dtype=np.float64)
        half = size / 2.0
        corners = []
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    corners.append(center + np.array([sx * half[0], sy * half[1], sz * half[2]]))
        projected = view.project_to_pixel(np.stack(corners))
    else:
        radius = float(occluder["radius_mm"])
        height = float(occluder["height_mm"])
        axis = view.normal
        ring_count = 24
        ring_points = []
        reference = np.array([1.0, 0.0, 0.0])
        if abs(float(np.dot(axis, reference))) > 0.9:
            reference = np.array([0.0, 1.0, 0.0])
        e1 = np.cross(axis, reference)
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(axis, e1)
        for sign in (-1.0, 1.0):
            ring_center = center + axis * (sign * height / 2.0)
            for index in range(ring_count):
                angle = 2.0 * math.pi * index / ring_count
                ring_points.append(
                    ring_center + radius * (math.cos(angle) * e1 + math.sin(angle) * e2)
                )
        projected = view.project_to_pixel(np.stack(ring_points))
    hull = _convex_hull_points(projected)
    return np.stack(hull) if hull else projected


def rasterize_polygon(polygon_px: np.ndarray, width: int, height: int) -> np.ndarray:
    if len(polygon_px) < 3:
        return np.zeros((height, width), dtype=bool)
    triangles = []
    origin = polygon_px[0]
    for index in range(1, len(polygon_px) - 1):
        triangles.append(np.stack([origin, polygon_px[index], polygon_px[index + 1]]))
    return rasterize_triangles(triangles, width, height)


def analyze_occlusion(
    topology: Topology,
    pose: FoldPose,
    screen: dict[str, Any],
    *,
    sample_steps: int = 96,
) -> dict[str, Any]:
    view = ScreenView.from_dict(screen)
    occluder_reports: list[dict[str, Any]] = []
    segment_records: list[dict[str, Any]] = []

    occluders = topology.dataset.get("occluders", []) or []
    for occluder in occluders:
        polygon = occluder_polygon_px(occluder, view)
        omask = rasterize_polygon(polygon, view.width_px, view.height_px)
        rows, cols = np.where(omask)
        footprint_bbox = (
            [int(cols.min()), int(rows.min()), int(cols.max()), int(rows.max())]
            if len(cols)
            else [0, 0, 0, 0]
        )
        occluder_reports.append(
            {
                "occluder_id": str(occluder["id"]),
                "kind": occluder.get("kind", "box"),
                "footprint_bbox_px": footprint_bbox,
                "footprint_area_px": int(omask.sum()),
                "polygon_px": [[round(float(x), 3), round(float(y), 3)] for x, y in polygon],
            }
        )

        for edge in topology.dataset["connection_edges"]:
            eid = str(edge["id"])
            p0 = view.project_to_pixel(pose.vertex_positions[str(edge["v0"])])[0]
            p1 = view.project_to_pixel(pose.vertex_positions[str(edge["v1"])])[0]
            samples = []
            covered_flags = []
            for step in range(sample_steps + 1):
                t = step / sample_steps
                point = p0 + t * (p1 - p0)
                col = int(math.floor(point[0]))
                row = int(math.floor(point[1]))
                inside = (
                    0 <= row < view.height_px
                    and 0 <= col < view.width_px
                    and bool(omask[row, col])
                )
                samples.append((t, point, inside))
                covered_flags.append(inside)
            covered_count = sum(covered_flags)
            if covered_count == 0:
                continue
            covered_ts = [samples[index][0] for index, flag in enumerate(covered_flags) if flag]
            first = samples[next(i for i, flag in enumerate(covered_flags) if flag)]
            last_index = max(i for i, flag in enumerate(covered_flags) if flag)
            last = samples[last_index]
            segment_records.append(
                {
                    "occluder_id": str(occluder["id"]),
                    "edge_id": eid,
                    "edge_kind": edge.get("kind", "connection"),
                    "referenced_facets": [str(ref) for ref in edge.get("facets", [])],
                    "p0_px": [round(float(p0[0]), 3), round(float(p0[1]), 3)],
                    "p1_px": [round(float(p1[0]), 3), round(float(p1[1]), 3)],
                    "entry_px": [round(float(first[1][0]), 3), round(float(first[1][1]), 3)],
                    "exit_px": [round(float(last[1][0]), 3), round(float(last[1][1]), 3)],
                    "covered_fraction": round(covered_count / (sample_steps + 1), 4),
                    "covered_t_range": [round(min(covered_ts), 4), round(max(covered_ts), 4)],
                }
            )

    segment_records.sort(key=lambda item: (item["occluder_id"], item["edge_id"]))
    return {
        "occluder_count": len(occluder_reports),
        "occluders": occluder_reports,
        "occluded_segment_count": len(segment_records),
        "occluded_segments": segment_records,
    }


# ---------------------------------------------------------------------------
# Rendering artifacts (PNG via stdlib writer + SVG)
# ---------------------------------------------------------------------------

def _plot_disk(image: np.ndarray, cx: float, cy: float, radius: int, color: tuple[int, int, int]) -> None:
    height, width, _ = image.shape
    r2 = radius * radius
    for row in range(max(0, int(cy - radius - 1)), min(height, int(cy + radius + 2))):
        for col in range(max(0, int(cx - radius - 1)), min(width, int(cx + radius + 2))):
            if (col - cx) ** 2 + (row - cy) ** 2 <= r2 + 0.25:
                image[row, col] = color


def _plot_line(
    image: np.ndarray,
    p0: np.ndarray | tuple[float, float],
    p1: np.ndarray | tuple[float, float],
    color: tuple[int, int, int],
    thickness: int = 1,
) -> None:
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    steps = max(1, int(math.hypot(x1 - x0, y1 - y0) * 1.5))
    radius = max(0, thickness // 2)
    for index in range(steps + 1):
        t = index / steps
        _plot_disk(image, x0 + t * (x1 - x0), y0 + t * (y1 - y0), radius, color)


def render_annotated_png(
    path: str,
    mask: np.ndarray,
    triangles_px: list[np.ndarray],
    analysis: dict[str, Any],
    occlusion: dict[str, Any],
    view: ScreenView,
    *,
    triangle_ids: list[str] | None = None,
    highlight_triangle_ids: list[str] | None = None,
) -> str:
    height, width = mask.shape
    image = np.full((height, width, 3), 255, dtype=np.uint8)
    image[mask] = np.array([214, 220, 228], dtype=np.uint8)

    # Occluder footprints (dark metal, translucent blend).
    for occluder in occlusion.get("occluders", []):
        polygon = np.asarray(occluder["polygon_px"], dtype=np.float64)
        omask = rasterize_polygon(polygon, width, height)
        blend = image.astype(np.float64)
        blend[omask] = 0.62 * blend[omask] + 0.38 * np.array([70, 72, 78])
        image = np.clip(blend, 0, 255).astype(np.uint8)
        for index in range(len(polygon)):
            _plot_line(image, polygon[index], polygon[(index + 1) % len(polygon)], (40, 42, 48), 2)

    # Facet triangle edges.
    for triangle in triangles_px:
        for index in range(3):
            _plot_line(
                image,
                triangle[index],
                triangle[(index + 1) % 3],
                (52, 60, 72),
                1,
            )

    # Penetrating triangle pairs highlighted in orange.
    if highlight_triangle_ids and triangle_ids:
        id_to_index = {facet_id: index for index, facet_id in enumerate(triangle_ids)}
        for facet_id in highlight_triangle_ids:
            triangle_index = id_to_index.get(facet_id)
            if triangle_index is None:
                continue
            triangle = triangles_px[triangle_index]
            for index in range(3):
                _plot_line(
                    image,
                    triangle[index],
                    triangle[(index + 1) % 3],
                    (255, 138, 0),
                    3,
                )

    # Closed contour loops in blue.
    for loop in analysis.get("loops", []):
        points = loop["contour_points_px"]
        color = (18, 74, 190) if loop["loop_type"] == "outer" else (150, 40, 200)
        for index in range(len(points)):
            _plot_line(image, points[index], points[(index + 1) % len(points)], color, 1)

    # Occluded contour segments in red.
    for segment in occlusion.get("occluded_segments", []):
        _plot_line(image, segment["p0_px"], segment["p1_px"], (220, 38, 38), 3)
        _plot_disk(image, segment["entry_px"][0], segment["entry_px"][1], 3, (220, 38, 38))
        _plot_disk(image, segment["exit_px"][0], segment["exit_px"][1], 3, (220, 38, 38))

    # Gap markers in magenta.
    for gap in analysis.get("gaps", []):
        if gap["kind"] == "contour_notch":
            marker = gap["deepest_point_px"]
        else:
            marker = gap["centroid_px"]
        _plot_disk(image, float(marker[0]), float(marker[1]), 4, (230, 0, 160))
        _plot_line(image, (marker[0] - 6, marker[1]), (marker[0] + 6, marker[1]), (230, 0, 160), 1)
        _plot_line(image, (marker[0], marker[1] - 6), (marker[0], marker[1] + 6), (230, 0, 160), 1)

    return str(write_png_rgb(path, image))


def render_shadow_png(path: str, mask: np.ndarray) -> str:
    gray = np.where(mask, np.uint8(0), np.uint8(255))
    return str(write_png_gray(path, gray))


def write_shadow_svg(
    path: str,
    topology: Topology,
    pose: FoldPose,
    view: ScreenView,
    analysis: dict[str, Any],
    occlusion: dict[str, Any],
    *,
    highlight_triangle_ids: list[str] | None = None,
) -> str:
    width, height = view.width_px, view.height_px
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
    ]
    for facet_id in topology.facet_ids:
        points = view.project_to_pixel(pose.facet_triangle(facet_id))
        point_text = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        parts.append(
            f'<polygon points="{point_text}" fill="#d6dce4" fill-opacity="0.85" '
            f'stroke="#34404f" stroke-width="1"/>'
        )
    for facet_id in highlight_triangle_ids or []:
        points = view.project_to_pixel(pose.facet_triangle(facet_id))
        point_text = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        parts.append(
            f'<polygon points="{point_text}" fill="none" stroke="#ff8a00" '
            f'stroke-width="2.6" stroke-linejoin="round"/>'
        )
    for occluder in occlusion.get("occluders", []):
        point_text = " ".join(f"{x:.2f},{y:.2f}" for x, y in occluder["polygon_px"])
        parts.append(
            f'<polygon points="{point_text}" fill="#46484e" fill-opacity="0.35" '
            f'stroke="#282a30" stroke-width="2"/>'
        )
    for loop in analysis.get("loops", []):
        points = loop["contour_points_px"]
        point_text = " ".join(f"{x},{y}" for x, y in points)
        color = "#124abe" if loop["loop_type"] == "outer" else "#9628c8"
        parts.append(
            f'<polygon points="{point_text}" fill="none" stroke="{color}" stroke-width="1.2"/>'
        )
    for segment in occlusion.get("occluded_segments", []):
        p0 = segment["p0_px"]
        p1 = segment["p1_px"]
        parts.append(
            f'<line x1="{p0[0]:.2f}" y1="{p0[1]:.2f}" x2="{p1[0]:.2f}" y2="{p1[1]:.2f}" '
            f'stroke="#dc2626" stroke-width="3" stroke-linecap="round"/>'
        )
    for gap in analysis.get("gaps", []):
        marker = gap["deepest_point_px"] if gap["kind"] == "contour_notch" else gap["centroid_px"]
        parts.append(
            f'<circle cx="{float(marker[0]):.2f}" cy="{float(marker[1]):.2f}" r="5" '
            f'fill="none" stroke="#e600a0" stroke-width="2"/>'
        )
    parts.append("</svg>")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return str(target)
