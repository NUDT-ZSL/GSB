from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageDraw


INF_DISTANCE = 1.0e18


def rect_polygon(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[float(x0), float(y0)], [float(x1), float(y0)],
            [float(x1), float(y1)], [float(x0), float(y1)]]


def polygon_centroid(points: Iterable[SequenceLike]) -> tuple[float, float]:
    pts = [(float(p[0]), float(p[1])) for p in points]
    if len(pts) < 3:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return sum(xs) / len(xs), sum(ys) / len(ys)
    twice_area = 0.0
    cx = 0.0
    cy = 0.0
    for i, (x0, y0) in enumerate(pts):
        x1, y1 = pts[(i + 1) % len(pts)]
        cross = x0 * y1 - x1 * y0
        twice_area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if abs(twice_area) < 1e-12:
        return sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts)
    return cx / (3.0 * twice_area), cy / (3.0 * twice_area)


SequenceLike = Any


def raster_polygon(points: Iterable[SequenceLike], height: int, width: int) -> np.ndarray:
    """Rasterize a polygon in image coordinates (x=column, y=row)."""
    image = Image.new("L", (int(width), int(height)), 0)
    draw = ImageDraw.Draw(image)
    poly = [(float(p[0]), float(p[1])) for p in points]
    draw.polygon(poly, fill=255)
    return np.asarray(image, dtype=np.uint8) > 0


def rectangle_mask(x0: float, y0: float, x1: float, y1: float,
                   height: int, width: int) -> np.ndarray:
    """Half-open pixel mask for integer grid coordinates.

    A rectangle from grid coordinate (x0, y0) to (x1, y1) owns pixel columns
    x0..x1-1 and rows y0..y1-1. Pixel center (x+0.5, y+0.5) maps into the
    continuous rectangle.
    """
    mask = np.zeros((height, width), dtype=bool)
    ix0 = max(0, int(np.floor(x0)))
    iy0 = max(0, int(np.floor(y0)))
    ix1 = min(width, int(np.ceil(x1)))
    iy1 = min(height, int(np.ceil(y1)))
    if ix1 > ix0 and iy1 > iy0:
        mask[iy0:iy1, ix0:ix1] = True
    return mask


def panel_mask(panel: dict[str, Any], height: int, width: int) -> np.ndarray:
    polygon = panel["polygon"]
    return polygon_mask(polygon, height, width)


def polygon_mask(points: Iterable[SequenceLike], height: int, width: int) -> np.ndarray:
    polygon = list(points)
    if len(polygon) == 4:
        xs = [p[0] for p in polygon]
        ys = [p[1] for p in polygon]
        if len(set(round(v, 9) for v in xs)) == 2 and len(set(round(v, 9) for v in ys)) == 2:
            return rectangle_mask(min(xs), min(ys), max(xs), max(ys), height, width)
    return raster_polygon(polygon, height, width)


def binary_erode_3x3(mask: np.ndarray) -> np.ndarray:
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    result = mask.copy()
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            result &= padded[1 + dy:1 + dy + mask.shape[0],
                              1 + dx:1 + dx + mask.shape[1]]
    return result


def boundary_pixel_coordinates(mask: np.ndarray) -> list[list[int]]:
    boundary = mask & ~binary_erode_3x3(mask)
    ys, xs = np.nonzero(boundary)
    return [[int(x), int(y)] for x, y in zip(xs, ys)]


def _edt_1d(values: np.ndarray) -> np.ndarray:
    """Lower envelope 1-D squared distance transform."""
    n = values.shape[0]
    vertices = np.zeros(n, dtype=np.int64)
    intersections = np.empty(n + 1, dtype=np.float64)
    output = np.empty(n, dtype=np.float64)
    k = 0
    vertices[0] = 0
    intersections[0] = -np.inf
    intersections[1] = np.inf
    for q in range(1, n):
        v = int(vertices[k])
        denominator = 2.0 * (q - v)
        if abs(denominator) < 1e-15:
            s = np.inf
        else:
            s = ((values[q] + q * q) - (values[v] + v * v)) / denominator
        while k > 0 and s <= intersections[k]:
            k -= 1
            v = int(vertices[k])
            denominator = 2.0 * (q - v)
            s = ((values[q] + q * q) - (values[v] + v * v)) / denominator
        k += 1
        vertices[k] = q
        intersections[k] = s
        intersections[k + 1] = np.inf
    k = 0
    for q in range(n):
        while intersections[k + 1] < q:
            k += 1
        v = int(vertices[k])
        output[q] = (q - v) * (q - v) + values[v]
    return output


def distance_to_sites(sites: np.ndarray) -> np.ndarray:
    """Euclidean distance from every pixel to the nearest True site."""
    height, width = sites.shape
    row_input = np.where(sites, 0.0, INF_DISTANCE)
    row_squared = np.empty((height, width), dtype=np.float64)
    for y in range(height):
        row_squared[y, :] = _edt_1d(row_input[y, :])
    squared = np.empty((height, width), dtype=np.float64)
    for x in range(width):
        squared[:, x] = _edt_1d(row_squared[:, x])
    return np.sqrt(np.maximum(squared, 0.0))


def distance_point_to_segment(px: float, py: float,
                              ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    length_sq = vx * vx + vy * vy
    if length_sq < 1e-18:
        return float(np.hypot(px - ax, py - ay))
    t = ((px - ax) * vx + (py - ay) * vy) / length_sq
    t = max(0.0, min(1.0, t))
    qx, qy = ax + t * vx, ay + t * vy
    return float(np.hypot(px - qx, py - qy))


def distance_point_to_polygon(point: tuple[float, float], polygon: list[list[float]]) -> float:
    distances = []
    for i, a in enumerate(polygon):
        b = polygon[(i + 1) % len(polygon)]
        distances.append(distance_point_to_segment(point[0], point[1], a[0], a[1], b[0], b[1]))
    return min(distances)


def polyline_length(points: list[list[float]]) -> float:
    return float(sum(np.hypot(points[i + 1][0] - points[i][0],
                               points[i + 1][1] - points[i][1])
                     for i in range(len(points) - 1)))


@dataclass
class GeometryResult:
    width: int
    height: int
    panel_masks: dict[str, np.ndarray]
    panel_boundary_masks: dict[str, np.ndarray]
    protection_masks: dict[str, np.ndarray]
    protection_mask: np.ndarray
    protection_weight: np.ndarray
    boundary_distance: np.ndarray
    partition: np.ndarray
    report: dict[str, Any]


def build_geometry(spec: dict[str, Any]) -> GeometryResult:
    width = int(spec["width"])
    height = int(spec["height"])

    panel_masks: dict[str, np.ndarray] = {}
    panel_boundary_masks: dict[str, np.ndarray] = {}
    panel_records: list[dict[str, Any]] = []
    partition = np.full((height, width), -1, dtype=np.int16)

    for index, panel in enumerate(spec["panels"]):
        pid = str(panel["id"])
        mask = panel_mask(panel, height, width)
        panel_masks[pid] = mask
        boundary_mask = mask & ~binary_erode_3x3(mask)
        panel_boundary_masks[pid] = boundary_mask
        boundary_pixels = boundary_pixel_coordinates(mask)
        interior_pixels = int(np.count_nonzero(mask))

        # Deterministic first-owner partition for overlap-safe audit maps.
        owner_slot = partition < 0
        partition[owner_slot & mask] = index

        panel_records.append({
            "id": pid,
            "role": panel.get("role", "face"),
            "polygon": panel["polygon"],
            "target_width": int(panel["target_width"]),
            "target_height": int(panel["target_height"]),
            "reference_fold_id": panel.get("reference_fold_id"),
            "pixel_area": interior_pixels,
            "boundary_pixel_count": len(boundary_pixels),
            "boundary_pixels": boundary_pixels,
        })

    protection_masks: dict[str, np.ndarray] = {}
    protection_union = np.zeros((height, width), dtype=bool)
    zone_records: list[dict[str, Any]] = []
    for zone in spec.get("protection_zones", []):
        zid = str(zone["id"])
        if "mask" in zone and zone["mask"] is not None:
            mask = np.asarray(zone["mask"], dtype=bool)
        else:
            mask = polygon_mask(zone["polygon"], height, width)
        protection_masks[zid] = mask
        protection_union |= mask
        centroid = polygon_centroid(zone["polygon"])
        assignments = []
        for panel in spec["panels"]:
            pid = str(panel["id"])
            overlap = int(np.count_nonzero(mask & panel_masks[pid]))
            if overlap > 0:
                assignments.append({"panel_id": pid, "overlap_pixels": overlap})
        zone_records.append({
            "id": zid,
            "label": zone.get("label", zid),
            "kind": zone.get("kind", "protection"),
            "polygon": zone["polygon"],
            "centroid_unfolded": [round(centroid[0], 6), round(centroid[1], 6)],
            "pixel_area": int(np.count_nonzero(mask)),
            "assigned_panels": assignments,
            "expected_panel_ids": zone.get("expected_panel_ids", []),
        })

    protection_weight = protection_union.astype(np.float64)
    boundary_distance = np.zeros((height, width), dtype=np.float64)
    for mask in panel_masks.values():
        distance = distance_to_sites(~mask)
        boundary_distance = np.maximum(boundary_distance, distance)

    fold_checks = []
    all_endpoints_inside = True
    panel_by_id = {str(p["id"]): p for p in spec["panels"]}
    for fold in spec.get("fold_lines", []):
        fid = str(fold["id"])
        points = fold["points"]
        endpoint_results = []
        for position, point in enumerate(points):
            x, y = float(point[0]), float(point[1])
            inside = (-1e-9 <= x <= width + 1e-9 and -1e-9 <= y <= height + 1e-9)
            all_endpoints_inside &= inside
            endpoint_results.append({
                "index": position,
                "coordinate": [round(x, 6), round(y, 6)],
                "inside_canvas": bool(inside),
                "distance_to_canvas_boundary": round(min(x, width - x, y, height - y), 6),
            })
        topology = []
        for pid in fold.get("panel_ids", []):
            panel = panel_by_id.get(str(pid))
            if panel is None:
                topology.append({"panel_id": str(pid), "found": False})
                continue
            endpoint_distances = [
                distance_point_to_polygon((float(p[0]), float(p[1])), panel["polygon"])
                for p in points
            ]
            topology.append({
                "panel_id": str(pid),
                "found": True,
                "max_endpoint_distance_to_panel_boundary_px": round(max(endpoint_distances), 6),
            })
        fold_checks.append({
            "id": fid,
            "points": points,
            "length_px": round(polyline_length(points), 6),
            "angle_deg": float(fold.get("angle_deg", 90.0)),
            "panel_ids": [str(p) for p in fold.get("panel_ids", [])],
            "endpoints": endpoint_results,
            "topology": topology,
            "all_endpoints_inside": all(item["inside_canvas"] for item in endpoint_results),
        })

    report = {
        "case_id": spec["case_id"],
        "canvas": {"width": width, "height": height},
        "coordinate_convention": "x=column right, y=row down; geometry units are image pixels",
        "panels": panel_records,
        "protection_zones": zone_records,
        "fold_lines": fold_checks,
        "all_fold_endpoints_inside": bool(all_endpoints_inside),
        "protection_weight_max": float(protection_weight.max()) if protection_weight.size else 0.0,
    }
    return GeometryResult(width, height, panel_masks, panel_boundary_masks,
                          protection_masks, protection_union, protection_weight,
                          boundary_distance, partition, report)


def save_geometry_arrays(path: str | Path, geometry: GeometryResult) -> None:
    np.savez_compressed(
        path,
        partition=geometry.partition,
        protection_mask=geometry.protection_mask,
        protection_weight=geometry.protection_weight,
        boundary_distance=geometry.boundary_distance,
        **{f"panel_mask_{pid}": mask for pid, mask in geometry.panel_masks.items()},
        **{f"panel_boundary_{pid}": mask for pid, mask in geometry.panel_boundary_masks.items()},
        **{f"zone_mask_{zid}": mask for zid, mask in geometry.protection_masks.items()},
    )
