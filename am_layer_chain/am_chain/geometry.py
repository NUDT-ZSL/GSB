from __future__ import annotations

from typing import Dict, Iterable, List, Sequence, Tuple

import numpy as np


SPARSE_Z_RANGES: Tuple[Tuple[float, float], ...] = ((0.50, 1.50),)


def layer_id_from_z(z: np.ndarray | float, layer_height: float, origin: float = 0.0) -> np.ndarray:
    values = np.asarray(z, dtype=float)
    return np.floor((values - origin) / layer_height + 1e-9).astype(np.int64)


def layer_z(layer: int | np.ndarray, layer_height: float, origin: float = 0.0) -> np.ndarray:
    return origin + np.asarray(layer, dtype=float) * layer_height


def layer_count_for_zmax(z_max: float, layer_height: float, origin: float = 0.0) -> int:
    return int(np.floor((z_max - origin) / layer_height + 1e-9)) + 1


def default_primitives() -> List[Dict]:
    return [
        {
            "id": "SUP-A",
            "segment_id": "SUP-A",
            "part_id": "SUP-A-P",
            "role": "support",
            "kind": "support_column",
            "primitive_type": "cylinder_z",
            "color": [0.16, 0.52, 0.96],
            "params": {"center": [-3.20, -0.80], "radius": 0.42, "z_min": 0.0, "z_max": 6.20},
        },
        {
            "id": "SUP-B",
            "segment_id": "SUP-B",
            "part_id": "SUP-B-P",
            "role": "support",
            "kind": "support_column",
            "primitive_type": "cylinder_z",
            "color": [0.10, 0.70, 0.86],
            "params": {"center": [0.00, 0.00], "radius": 0.55, "z_min": 0.0, "z_max": 4.20},
        },
        {
            "id": "SUP-GAP-L",
            "segment_id": "SUP-GAP",
            "part_id": "SUP-GAP-LOW",
            "role": "support",
            "kind": "support_column_with_gap",
            "primitive_type": "cylinder_z",
            "color": [0.34, 0.42, 0.95],
            "params": {"center": [2.10, -1.70], "radius": 0.40, "z_min": 0.0, "z_max": 2.00},
            "manual_marker": "DAN-GAP-01",
        },
        {
            "id": "SUP-GAP-H",
            "segment_id": "SUP-GAP",
            "part_id": "SUP-GAP-HIGH",
            "role": "support",
            "kind": "support_column_with_gap",
            "primitive_type": "cylinder_z",
            "color": [0.34, 0.42, 0.95],
            "params": {"center": [2.10, -1.70], "radius": 0.40, "z_min": 2.90, "z_max": 5.10},
            "manual_marker": "DAN-GAP-01",
        },
        {
            "id": "SUP-SHIFT-L",
            "segment_id": "SUP-SHIFT",
            "part_id": "SUP-SHIFT-LOW",
            "role": "support",
            "kind": "support_column_lateral_shift",
            "primitive_type": "cylinder_z",
            "color": [0.58, 0.32, 0.92],
            "params": {"center": [-1.60, 1.70], "radius": 0.38, "z_min": 0.0, "z_max": 2.90},
            "manual_marker": "DAN-SHIFT-01",
        },
        {
            "id": "SUP-SHIFT-H",
            "segment_id": "SUP-SHIFT",
            "part_id": "SUP-SHIFT-HIGH",
            "role": "support",
            "kind": "support_column_lateral_shift",
            "primitive_type": "cylinder_z",
            "color": [0.58, 0.32, 0.92],
            "params": {"center": [-0.80, 1.70], "radius": 0.38, "z_min": 3.00, "z_max": 5.40},
            "manual_marker": "DAN-SHIFT-01",
        },
        {
            "id": "OVH-A",
            "segment_id": "OVH-A",
            "part_id": "OVH-A-BEAM",
            "role": "overhang",
            "kind": "cantilever_overhang",
            "primitive_type": "box",
            "color": [1.00, 0.55, 0.12],
            "params": {"center": [1.55, 0.00, 4.30], "half_extents": [2.00, 0.42, 0.30]},
            "check_region": {
                "x_min": 1.00,
                "x_max": 3.55,
                "y_min": -0.42,
                "y_max": 0.42,
                "z_min": 4.00,
                "z_max": 4.60,
            },
            "support_root_segment": "SUP-B",
            "manual_marker": "DAN-OVH-01",
        },
        {
            "id": "WALL-01",
            "segment_id": "WALL-01",
            "part_id": "WALL-01-P",
            "role": "thin_wall",
            "kind": "thin_wall",
            "primitive_type": "box",
            "color": [0.20, 0.82, 0.55],
            "params": {"center": [4.25, 0.00, 2.50], "half_extents": [0.07, 2.10, 2.50]},
        },
    ]


def camera_views(azimuths: Sequence[float], elevations: Sequence[float], weights: Sequence[float]) -> List[Dict]:
    return [
        {
            "view_id": view_id,
            "azimuth_deg": float(azimuth),
            "elevation_deg": float(elevation),
            "sight_weight": float(weight),
        }
        for view_id, (azimuth, elevation, weight) in enumerate(zip(azimuths, elevations, weights))
    ]


def cylinder_sdf(points: np.ndarray, params: Dict) -> np.ndarray:
    center = np.asarray(params["center"], dtype=float)
    radius = float(params["radius"])
    z_min = float(params["z_min"])
    z_max = float(params["z_max"])
    dx = points[:, 0] - center[0]
    dy = points[:, 1] - center[1]
    radial_sd = np.hypot(dx, dy) - radius
    z_sd = np.maximum(z_min - points[:, 2], points[:, 2] - z_max)
    outside = np.hypot(np.maximum(radial_sd, 0.0), np.maximum(z_sd, 0.0))
    inside = np.minimum(np.maximum(radial_sd, z_sd), 0.0)
    return outside + inside


def box_sdf(points: np.ndarray, params: Dict) -> np.ndarray:
    center = np.asarray(params["center"], dtype=float)
    half = np.asarray(params["half_extents"], dtype=float)
    q = np.abs(points - center) - half
    outside = np.linalg.norm(np.maximum(q, 0.0), axis=1)
    inside = np.minimum(np.max(q, axis=1), 0.0)
    return outside + inside


def primitive_sdf(primitive: Dict, points: np.ndarray) -> np.ndarray:
    if primitive["primitive_type"] == "cylinder_z":
        return cylinder_sdf(points, primitive["params"])
    if primitive["primitive_type"] == "box":
        return box_sdf(points, primitive["params"])
    raise ValueError(f"Unknown primitive type: {primitive['primitive_type']}")


def sdf_gradient(primitive: Dict, points: np.ndarray, eps: float = 1.0e-3) -> np.ndarray:
    gradient = np.zeros_like(points, dtype=float)
    for axis in range(3):
        plus = points.copy()
        minus = points.copy()
        plus[:, axis] += eps
        minus[:, axis] -= eps
        gradient[:, axis] = (primitive_sdf(primitive, plus) - primitive_sdf(primitive, minus)) / (2.0 * eps)
    norms = np.linalg.norm(gradient, axis=1, keepdims=True)
    return gradient / np.maximum(norms, 1.0e-12)


def nearest_primitive(points: np.ndarray, primitives: Sequence[Dict], chunk_size: int = 4096) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    signed = np.empty(len(points), dtype=float)
    absolute = np.empty(len(points), dtype=float)
    index = np.empty(len(points), dtype=np.int64)
    for start in range(0, len(points), chunk_size):
        batch = points[start : start + chunk_size]
        distances = np.stack([primitive_sdf(primitive, batch) for primitive in primitives], axis=1)
        local_index = np.argmin(np.abs(distances), axis=1)
        rows = np.arange(len(batch))
        signed[start : start + len(batch)] = distances[rows, local_index]
        absolute[start : start + len(batch)] = np.abs(distances[rows, local_index])
        index[start : start + len(batch)] = local_index
    return signed, absolute, index


def primitive_bounds(primitives: Sequence[Dict]) -> Tuple[np.ndarray, np.ndarray]:
    mins = np.full(3, np.inf)
    maxs = np.full(3, -np.inf)
    for primitive in primitives:
        params = primitive["params"]
        if primitive["primitive_type"] == "cylinder_z":
            cx, cy = params["center"]
            radius = params["radius"]
            low = [cx - radius, cy - radius, params["z_min"]]
            high = [cx + radius, cy + radius, params["z_max"]]
        else:
            center = np.asarray(params["center"])
            half = np.asarray(params["half_extents"])
            low = (center - half).tolist()
            high = (center + half).tolist()
        mins = np.minimum(mins, low)
        maxs = np.maximum(maxs, high)
    return mins, maxs


def primitive_z_min(primitive: Dict) -> float:
    params = primitive["params"]
    if primitive["primitive_type"] == "cylinder_z":
        return float(params["z_min"])
    return float(np.asarray(params["center"])[2] - np.asarray(params["half_extents"])[2])


def primitive_z_max(primitive: Dict) -> float:
    params = primitive["params"]
    if primitive["primitive_type"] == "cylinder_z":
        return float(params["z_max"])
    return float(np.asarray(params["center"])[2] + np.asarray(params["half_extents"])[2])


def sample_primitive_points(primitive: Dict, rng: np.random.Generator, density: float = 95.0, noise_sigma: float = 0.004) -> Tuple[np.ndarray, np.ndarray]:
    positions: List[np.ndarray] = []
    normals: List[np.ndarray] = []
    params = primitive["params"]

    if primitive["primitive_type"] == "cylinder_z":
        cx, cy = params["center"]
        radius = float(params["radius"])
        z_min = float(params["z_min"])
        z_max = float(params["z_max"])
        side_area = 2.0 * np.pi * radius * (z_max - z_min)
        side_count = max(24, int(round(side_area * density)))
        theta = rng.uniform(0.0, 2.0 * np.pi, side_count)
        z_values = rng.uniform(z_min, z_max, side_count)
        side_points = np.column_stack(
            [cx + radius * np.cos(theta), cy + radius * np.sin(theta), z_values]
        )
        side_normals = np.column_stack([np.cos(theta), np.sin(theta), np.zeros(side_count)])
        positions.append(side_points)
        normals.append(side_normals)

        cap_area = np.pi * radius * radius
        cap_count = max(12, int(round(cap_area * density * 1.35)))
        radial = radius * np.sqrt(rng.random(cap_count))
        theta = rng.uniform(0.0, 2.0 * np.pi, cap_count)
        for z_cap, sign in ((z_min, -1.0), (z_max, 1.0)):
            cap_points = np.column_stack(
                [cx + radial * np.cos(theta), cy + radial * np.sin(theta), np.full(cap_count, z_cap)]
            )
            cap_normals = np.column_stack([np.zeros(cap_count), np.zeros(cap_count), np.full(cap_count, sign)])
            positions.append(cap_points)
            normals.append(cap_normals)
    else:
        center = np.asarray(params["center"], dtype=float)
        half = np.asarray(params["half_extents"], dtype=float)
        for axis in range(3):
            varying = [axis_index for axis_index in range(3) if axis_index != axis]
            for sign in (-1.0, 1.0):
                area = 2.0 * half[varying[0]] * 2.0 * half[varying[1]]
                count = max(18, int(round(area * density)))
                values = [rng.uniform(-half[other], half[other], count) for other in varying]
                points = np.zeros((count, 3))
                points[:, axis] = center[axis] + sign * half[axis]
                points[:, varying[0]] = center[varying[0]] + values[0]
                points[:, varying[1]] = center[varying[1]] + values[1]
                normal = np.zeros((count, 3))
                normal[:, axis] = sign
                positions.append(points)
                normals.append(normal)

    points = np.vstack(positions)
    reference_normals = np.vstack(normals)
    if noise_sigma > 0.0:
        points = points + rng.normal(0.0, noise_sigma, size=points.shape)
    norms = np.linalg.norm(reference_normals, axis=1, keepdims=True)
    return points, reference_normals / np.maximum(norms, 1.0e-12)


def polygon_area_2d(polygon: np.ndarray) -> float:
    x = polygon[:, 0]
    y = polygon[:, 1]
    return 0.5 * float(np.abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def sample_polyline_with_normals(points: np.ndarray, normals: np.ndarray, spacing: float = 0.12) -> Tuple[np.ndarray, np.ndarray]:
    sampled_points: List[np.ndarray] = []
    sampled_normals: List[np.ndarray] = []
    count = len(points)
    for index in range(count):
        start = points[index]
        end = points[(index + 1) % count]
        normal = normals[index]
        length = float(np.linalg.norm(end - start))
        steps = max(1, int(np.ceil(length / spacing)))
        parameters = np.linspace(0.0, 1.0, steps, endpoint=True)
        sampled_points.append(start[None, :] + parameters[:, None] * (end - start)[None, :])
        sampled_normals.append(np.repeat(normal[None, :], steps, axis=0))
    return np.vstack(sampled_points), np.vstack(sampled_normals)


def slice_contours(primitives: Sequence[Dict], layer_height: float, spacing: float = 0.12) -> List[Dict]:
    z_max = max(primitive_z_max(primitive) for primitive in primitives)
    layer_count = layer_count_for_zmax(z_max, layer_height)
    contours: List[Dict] = []
    for layer in range(layer_count):
        z = layer * layer_height
        polygons: List[Dict] = []
        for primitive in primitives:
            params = primitive["params"]
            intersects = False
            polygon_xy = None
            edge_normals = None
            if primitive["primitive_type"] == "cylinder_z":
                z_min = float(params["z_min"])
                z_high = float(params["z_max"])
                if z_min - 1.0e-9 <= z <= z_high + 1.0e-9:
                    intersects = True
                    cx, cy = params["center"]
                    radius = float(params["radius"])
                    angles = np.linspace(0.0, 2.0 * np.pi, 72, endpoint=False)
                    polygon_xy = np.column_stack([cx + radius * np.cos(angles), cy + radius * np.sin(angles)])
                    edge_normals = np.column_stack([np.cos(angles), np.sin(angles)])
            else:
                center = np.asarray(params["center"], dtype=float)
                half = np.asarray(params["half_extents"], dtype=float)
                if center[2] - half[2] - 1.0e-9 <= z <= center[2] + half[2] + 1.0e-9:
                    intersects = True
                    x0, x1 = center[0] - half[0], center[0] + half[0]
                    y0, y1 = center[1] - half[1], center[1] + half[1]
                    polygon_xy = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=float)
                    edge_normals = np.array([[0.0, -1.0], [1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]], dtype=float)
            if intersects and polygon_xy is not None and edge_normals is not None:
                dense_xy, dense_normals = sample_polyline_with_normals(polygon_xy, edge_normals, spacing)
                polygons.append(
                    {
                        "primitive_id": primitive["id"],
                        "segment_id": primitive["segment_id"],
                        "kind": primitive["kind"],
                        "points": dense_xy.tolist(),
                        "normals": dense_normals.tolist(),
                        "polygon": polygon_xy.tolist(),
                    }
                )
        contours.append({"layer_id": layer, "z": float(z), "polygons": polygons})
    return contours


class ContourSolid:
    def __init__(self, contours: Sequence[Dict], layer_height: float):
        self.layer_height = layer_height
        self.records: List[Tuple[str, float, np.ndarray]] = []
        self.z_ranges: Dict[str, Tuple[float, float]] = {}
        for layer_contour in contours:
            z = float(layer_contour["z"])
            for polygon in layer_contour["polygons"]:
                primitive_id = polygon["primitive_id"]
                poly = np.asarray(polygon["polygon"], dtype=float)
                self.records.append((primitive_id, z, poly))
                low, high = self.z_ranges.get(primitive_id, (z, z))
                self.z_ranges[primitive_id] = (min(low, z), max(high, z))

    def inside(self, points: np.ndarray, z_tolerance: float = 0.025) -> np.ndarray:
        from matplotlib.path import Path

        result = np.zeros(len(points), dtype=bool)
        xy = points[:, :2]
        z_values = points[:, 2]
        for primitive_id, z_plane, polygon in self.records:
            z_low, z_high = self.z_ranges[primitive_id]
            z_mask = (z_values >= z_low - z_tolerance) & (z_values <= z_high + z_tolerance)
            if not np.any(z_mask):
                continue
            path = Path(polygon)
            contains = path.contains_points(xy[z_mask])
            result[np.where(z_mask)[0][contains]] = True
        return result
