from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .config import PipelineConfig
from .geometry import layer_id_from_z
from .voxel import VoxelData


@dataclass
class SDFGrid:
    origin: np.ndarray
    spacing: float
    data: np.ndarray
    gradient_zyx: np.ndarray

    @property
    def shape_zyx(self) -> Tuple[int, int, int]:
        return tuple(int(value) for value in self.data.shape)  # type: ignore[return-value]

    @property
    def max_q_xyz(self) -> np.ndarray:
        nz, ny, nx = self.shape_zyx
        return np.array([nx - 1, ny - 1, nz - 1], dtype=float) - 1.0e-7

    def _trilinear(self, array_zyx: np.ndarray, point: np.ndarray) -> float:
        q = (np.asarray(point, dtype=float) - self.origin) / self.spacing
        q = np.clip(q, 0.0, self.max_q_xyz)
        q0 = np.floor(q).astype(np.int64)
        fraction = q - q0
        ix0, iy0, iz0 = int(q0[0]), int(q0[1]), int(q0[2])
        fx, fy, fz = float(fraction[0]), float(fraction[1]), float(fraction[2])
        c000 = array_zyx[iz0, iy0, ix0]
        c100 = array_zyx[iz0, iy0, ix0 + 1]
        c010 = array_zyx[iz0, iy0 + 1, ix0]
        c110 = array_zyx[iz0, iy0 + 1, ix0 + 1]
        c001 = array_zyx[iz0 + 1, iy0, ix0]
        c101 = array_zyx[iz0 + 1, iy0, ix0 + 1]
        c011 = array_zyx[iz0 + 1, iy0 + 1, ix0]
        c111 = array_zyx[iz0 + 1, iy0 + 1, ix0 + 1]
        x00 = c000 * (1.0 - fx) + c100 * fx
        x10 = c010 * (1.0 - fx) + c110 * fx
        x01 = c001 * (1.0 - fx) + c101 * fx
        x11 = c011 * (1.0 - fx) + c111 * fx
        y0 = x00 * (1.0 - fy) + x10 * fy
        y1 = x01 * (1.0 - fy) + x11 * fy
        return float(y0 * (1.0 - fz) + y1 * fz)

    def sample(self, point: np.ndarray) -> float:
        return self._trilinear(self.data, point)

    def gradient(self, point: np.ndarray) -> np.ndarray:
        gz = self._trilinear(self.gradient_zyx[0], point)
        gy = self._trilinear(self.gradient_zyx[1], point)
        gx = self._trilinear(self.gradient_zyx[2], point)
        return np.array([gx, gy, gz], dtype=float)


def _edt_line_squared(line: np.ndarray) -> np.ndarray:
    n = len(line)
    values = line.astype(float).copy()
    infinity = 1.0e12
    values = np.where(np.isfinite(values), values, infinity)
    vertices = np.zeros(n, dtype=np.int64)
    boundaries = np.full(n + 1, np.inf, dtype=float)
    boundaries[0] = -np.inf
    k = 0
    vertices[0] = 0
    for q in range(1, n):
        intersection = ((values[q] + q * q) - (values[vertices[k]] + vertices[k] * vertices[k])) / (
            2.0 * (q - vertices[k])
        )
        while k > 0 and intersection <= boundaries[k]:
            k -= 1
            intersection = ((values[q] + q * q) - (values[vertices[k]] + vertices[k] * vertices[k])) / (
                2.0 * (q - vertices[k])
            )
        k += 1
        vertices[k] = q
        boundaries[k] = intersection
        boundaries[k + 1] = np.inf
    result = np.empty(n, dtype=float)
    k = 0
    for q in range(n):
        while boundaries[k + 1] < q:
            k += 1
        site = int(vertices[k])
        result[q] = values[site] + (q - site) ** 2
    return result


def euclidean_distance_to_mask(mask: np.ndarray, spacing: float) -> np.ndarray:
    try:
        from scipy.ndimage import distance_transform_edt

        return distance_transform_edt(~mask, sampling=float(spacing))
    except Exception:
        squared = np.where(mask, 0.0, 1.0e12).astype(float)
        for axis in range(3):
            moved = np.moveaxis(squared, axis, -1)
            transformed = np.empty_like(moved)
            for line_index in np.ndindex(moved.shape[:-1]):
                transformed[line_index] = _edt_line_squared(moved[line_index])
            squared = np.moveaxis(transformed, -1, axis)
        return np.sqrt(np.minimum(squared, 1.0e12)) * spacing


def _inside_grid(contours: Sequence[Dict], origin: np.ndarray, spacing: float,
                  shape_zyx: Tuple[int, int, int], cfg: PipelineConfig) -> np.ndarray:
    from matplotlib.path import Path

    nz, ny, nx = shape_zyx
    gx = origin[0] + np.arange(nx) * spacing
    gy = origin[1] + np.arange(ny) * spacing
    gz = origin[2] + np.arange(nz) * spacing
    grid_x, grid_y = np.meshgrid(gx, gy, indexing="xy")
    query_xy = np.column_stack([grid_x.ravel(), grid_y.ravel()])
    inside_by_layer: Dict[int, np.ndarray] = {}
    for layer_contour in contours:
        layer_id = int(layer_contour["layer_id"])
        inside = np.zeros(len(query_xy), dtype=bool)
        for polygon in layer_contour["polygons"]:
            path = Path(np.asarray(polygon["polygon"], dtype=float))
            inside |= path.contains_points(query_xy)
        inside_by_layer[layer_id] = inside.reshape(ny, nx)
    raw_layer = np.floor((gz - cfg.layer_origin) / cfg.layer_height + 1.0e-9).astype(np.int64)
    layer_for_z = np.clip(raw_layer, 0, len(contours) - 1)
    result = np.zeros((nz, ny, nx), dtype=bool)
    for iz, layer_id in enumerate(layer_for_z):
        if 0 <= int(raw_layer[iz]) < len(contours):
            result[iz] = inside_by_layer[int(layer_id)]
    return result


def build_sdf_grid(vox: VoxelData, sample: Dict[str, Any], cfg: PipelineConfig) -> SDFGrid:
    contours = sample["contours"]
    points = np.asarray(sample["points"], dtype=float)
    bounds_min = np.asarray(sample["bounds"][0], dtype=float)
    bounds_max = np.asarray(sample["bounds"][1], dtype=float)
    spacing = float(cfg.voxel_size)
    origin = np.floor(bounds_min / spacing) * spacing
    end = bounds_max
    shape_xyz = np.ceil((end - origin) / spacing + 1.0e-9).astype(np.int64) + 1
    nx, ny, nz = (int(shape_xyz[0]), int(shape_xyz[1]), int(shape_xyz[2]))
    shape_zyx = (nz, ny, nx)
    total_cells = nz * ny * nx

    mask = np.zeros(shape_zyx, dtype=bool)
    point_indices = np.rint((points - origin) / spacing).astype(np.int64)
    valid = (
        (point_indices[:, 0] >= 0) & (point_indices[:, 0] < nx)
        & (point_indices[:, 1] >= 0) & (point_indices[:, 1] < ny)
        & (point_indices[:, 2] >= 0) & (point_indices[:, 2] < nz)
    )
    point_indices = point_indices[valid]
    mask[point_indices[:, 2], point_indices[:, 1], point_indices[:, 0]] = True

    contour_points: List[np.ndarray] = []
    contour_normals: List[np.ndarray] = []
    for layer_contour in contours:
        z = float(layer_contour["z"])
        for polygon in layer_contour["polygons"]:
            xy = np.asarray(polygon["points"], dtype=float)
            normal_xy = np.asarray(polygon["normals"], dtype=float)
            contour_points.append(np.column_stack([xy, np.full(len(xy), z)]))
            contour_normals.append(np.column_stack([normal_xy, np.zeros(len(xy))]))
    contour_centers = np.vstack(contour_points)
    contour_normal_array = np.vstack(contour_normals)
    contour_weights = np.full(len(contour_centers), 1.6, dtype=float)

    source_centers = np.vstack([vox.centers, contour_centers])
    source_normals = np.vstack([vox.normals, contour_normal_array])
    source_weights = np.concatenate([vox.counts.astype(float) * vox.confidence, contour_weights])
    source_normals /= np.maximum(np.linalg.norm(source_normals, axis=1, keepdims=True), 1.0e-12)

    source_indices = np.rint((source_centers - origin) / spacing).astype(np.int64)
    valid_source = (
        (source_indices[:, 0] >= 0) & (source_indices[:, 0] < nx)
        & (source_indices[:, 1] >= 0) & (source_indices[:, 1] < ny)
        & (source_indices[:, 2] >= 0) & (source_indices[:, 2] < nz)
    )
    source_centers = source_centers[valid_source]
    source_normals = source_normals[valid_source]
    source_weights = source_weights[valid_source]
    source_indices = source_indices[valid_source]
    mask[source_indices[:, 2], source_indices[:, 1], source_indices[:, 0]] = True

    dilated_mask = mask.copy()
    for oz, oy, ox in product((-1, 0, 1), repeat=3):
        if oz == 0 and oy == 0 and ox == 0:
            continue
        dilated_mask |= np.roll(mask, shift=(oz, oy, ox), axis=(0, 1, 2))
    unsigned_distance = euclidean_distance_to_mask(dilated_mask, spacing)

    radius_cells = int(np.ceil(cfg.truncation / spacing)) + 1
    offsets: List[Tuple[int, int, int]] = []
    for ox in range(-radius_cells, radius_cells + 1):
        for oy in range(-radius_cells, radius_cells + 1):
            for oz in range(-radius_cells, radius_cells + 1):
                if np.sqrt(ox * ox + oy * oy + oz * oz) * spacing <= cfg.truncation + 1.0e-9:
                    offsets.append((ox, oy, oz))

    numerator = np.zeros(total_cells, dtype=float)
    denominator = np.zeros(total_cells, dtype=float)
    for ox, oy, oz in offsets:
        node_indices = source_indices + np.array([ox, oy, oz], dtype=np.int64)
        valid_node = (
            (node_indices[:, 0] >= 0) & (node_indices[:, 0] < nx)
            & (node_indices[:, 1] >= 0) & (node_indices[:, 1] < ny)
            & (node_indices[:, 2] >= 0) & (node_indices[:, 2] < nz)
        )
        if not np.any(valid_node):
            continue
        node_indices = node_indices[valid_node]
        centers = source_centers[valid_node]
        normals = source_normals[valid_node]
        weights = source_weights[valid_node]
        node_coordinates = origin + node_indices * spacing
        signed_distance = np.sum((node_coordinates - centers) * normals, axis=1)
        signed_distance = np.clip(signed_distance, -cfg.truncation, cfg.truncation)
        flat_indices = (node_indices[:, 2] * ny + node_indices[:, 1]) * nx + node_indices[:, 0]
        numerator += np.bincount(
            flat_indices, weights=weights * signed_distance, minlength=total_cells
        )
        denominator += np.bincount(flat_indices, weights=weights, minlength=total_cells)

    numerator_grid = numerator.reshape(shape_zyx)
    denominator_grid = denominator.reshape(shape_zyx)
    fused = np.divide(
        numerator_grid,
        np.maximum(denominator_grid, 1.0e-12),
        out=np.full(shape_zyx, np.nan, dtype=float),
        where=denominator_grid > 1.0e-8,
    )

    inside_grid = _inside_grid(contours, origin, spacing, shape_zyx, cfg)
    sign = np.where(inside_grid, -1.0, 1.0)
    base_distance = np.minimum(unsigned_distance, 10.0)
    sdf = sign * base_distance
    reliable = denominator_grid > 1.0e-8
    use_fused = reliable & np.isfinite(fused) & (np.abs(fused) <= cfg.truncation * 1.6)
    sdf[use_fused] = fused[use_fused]
    wrong_sign = (np.sign(sdf) != sign) & (sdf != 0.0)
    sdf[wrong_sign] = sign[wrong_sign] * np.abs(sdf[wrong_sign])

    gradient_zyx = np.stack(np.gradient(sdf, spacing, axis=(0, 1, 2)), axis=0)
    return SDFGrid(origin=origin, spacing=spacing, data=sdf, gradient_zyx=gradient_zyx)


def build_cameras(bounds_min: np.ndarray, bounds_max: np.ndarray,
                  camera_specs: Sequence[Dict], cfg: PipelineConfig) -> List[Dict[str, Any]]:
    target = (np.asarray(bounds_min) + np.asarray(bounds_max)) / 2.0
    corners = np.array(list(product([bounds_min[0], bounds_max[0]], [bounds_min[1], bounds_max[1]], [bounds_min[2], bounds_max[2]])))
    world_up = np.array([0.0, 0.0, 1.0])
    cameras: List[Dict[str, Any]] = []
    for spec in camera_specs:
        azimuth = np.radians(float(spec["azimuth_deg"]))
        elevation = np.radians(float(spec["elevation_deg"]))
        target_to_eye = np.array(
            [np.cos(elevation) * np.cos(azimuth), np.cos(elevation) * np.sin(azimuth), np.sin(elevation)]
        )
        eye = target + target_to_eye * float(cfg.camera_distance)
        forward = -target_to_eye / np.linalg.norm(target_to_eye)
        right = np.cross(forward, world_up)
        right /= np.linalg.norm(right)
        camera_up = np.cross(right, forward)
        camera_up /= np.linalg.norm(camera_up)
        projected_u = (corners - target) @ right
        projected_v = (corners - target) @ camera_up
        u_min, u_max = float(projected_u.min() - 0.35), float(projected_u.max() + 0.35)
        v_min, v_max = float(projected_v.min() - 0.35), float(projected_v.max() + 0.35)
        nu = int(np.clip(np.ceil((u_max - u_min) / cfg.ray_spacing), 24, 150))
        nv = int(np.clip(np.ceil((v_max - v_min) / cfg.ray_spacing), 24, 120))
        cameras.append(
            {
                "view_id": int(spec["view_id"]),
                "azimuth_deg": float(spec["azimuth_deg"]),
                "elevation_deg": float(spec["elevation_deg"]),
                "sight_weight": float(spec.get("sight_weight", 1.0)),
                "target": target,
                "eye": eye,
                "forward": forward,
                "right": right,
                "up": camera_up,
                "u_values": np.linspace(u_min, u_max, nu),
                "v_values": np.linspace(v_min, v_max, nv),
            }
        )
    return cameras


def _ray_box_interval(origin: np.ndarray, direction: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> Tuple[float, float]:
    t_enter = -np.inf
    t_exit = np.inf
    epsilon = 1.0e-12
    for axis in range(3):
        if abs(float(direction[axis])) < epsilon:
            if origin[axis] < lower[axis] - epsilon or origin[axis] > upper[axis] + epsilon:
                return np.inf, -np.inf
            continue
        t1 = (lower[axis] - origin[axis]) / direction[axis]
        t2 = (upper[axis] - origin[axis]) / direction[axis]
        axis_enter = min(t1, t2)
        axis_exit = max(t1, t2)
        t_enter = max(t_enter, axis_enter)
        t_exit = min(t_exit, axis_exit)
    return float(t_enter), float(t_exit)


def trace_camera_view(grid: SDFGrid, camera: Dict[str, Any], cfg: PipelineConfig) -> Dict[str, Any]:
    u_values = camera["u_values"]
    v_values = camera["v_values"]
    nu, nv = len(u_values), len(v_values)
    hit = np.zeros((nv, nu), dtype=bool)
    truncated = np.zeros((nv, nu), dtype=bool)
    points = np.full((nv, nu, 3), np.nan, dtype=float)
    normals = np.full((nv, nu, 3), np.nan, dtype=float)
    hit_t = np.full((nv, nu), np.nan, dtype=float)
    steps = np.zeros((nv, nu), dtype=np.int64)
    rows: List[Dict[str, Any]] = []

    field_lower = grid.origin
    field_upper = grid.origin + np.asarray(grid.shape_zyx[::-1], dtype=float) * grid.spacing - grid.spacing
    forward = camera["forward"]
    right = camera["right"]
    up = camera["up"]
    eye = camera["eye"]

    for j, v_value in enumerate(v_values):
        for i, u_value in enumerate(u_values):
            ray_origin = eye + u_value * right + v_value * up
            t_enter, t_exit = _ray_box_interval(ray_origin, forward, field_lower, field_upper)
            t = max(t_enter, 0.0)
            step_count = 0
            found = False
            is_truncated = False
            point = None
            value = 0.0
            if t_exit >= t:
                for _ in range(cfg.ray_max_steps):
                    point = ray_origin + forward * t
                    value = grid.sample(point)
                    step_count += 1
                    if abs(value) <= cfg.ray_hit_eps:
                        found = True
                        break
                    advance = float(np.clip(abs(value) * 0.85, cfg.ray_min_step, cfg.ray_max_advance))
                    t += advance
                    if t > t_exit:
                        break
                if not found and step_count >= cfg.ray_max_steps:
                    is_truncated = True

            steps[j, i] = step_count
            truncated[j, i] = is_truncated
            row: Dict[str, Any] = {
                "view_id": camera["view_id"],
                "azimuth_deg": camera["azimuth_deg"],
                "elevation_deg": camera["elevation_deg"],
                "ray_i": i,
                "ray_j": j,
                "u": float(u_value),
                "v": float(v_value),
                "steps": int(step_count),
                "hit": bool(found),
                "truncated": bool(is_truncated),
                "t_hit": "",
                "x": "",
                "y": "",
                "z": "",
                "nx": "",
                "ny": "",
                "nz": "",
            }
            if found:
                normal = grid.gradient(point)
                normal_norm = float(np.linalg.norm(normal))
                if normal_norm > 1.0e-8:
                    normal = normal / normal_norm
                else:
                    normal = np.array([0.0, 0.0, 1.0])
                hit[j, i] = True
                points[j, i] = point
                normals[j, i] = normal
                hit_t[j, i] = float(t)
                row.update(
                    {
                        "t_hit": float(t),
                        "x": float(point[0]),
                        "y": float(point[1]),
                        "z": float(point[2]),
                        "nx": float(normal[0]),
                        "ny": float(normal[1]),
                        "nz": float(normal[2]),
                    }
                )
            rows.append(row)

    return {
        "camera": camera,
        "hit": hit,
        "points": points,
        "normals": normals,
        "t": hit_t,
        "steps": steps,
        "truncated": truncated,
        "rows": rows,
    }


def trace_all_views(grid: SDFGrid, cameras: Sequence[Dict[str, Any]], cfg: PipelineConfig) -> Dict[str, Any]:
    maps = [trace_camera_view(grid, camera, cfg) for camera in cameras]
    rows: List[Dict[str, Any]] = []
    for view_map in maps:
        rows.extend(view_map["rows"])
    hit_count = int(sum(int(np.sum(view_map["hit"])) for view_map in maps))
    truncated_count = int(sum(int(np.sum(view_map["truncated"])) for view_map in maps))
    ray_count = int(sum(view_map["hit"].size for view_map in maps))
    return {
        "cameras": cameras,
        "maps": maps,
        "rows": rows,
        "ray_count": ray_count,
        "hit_ray_count": hit_count,
        "truncated_ray_count": truncated_count,
        "missed_ray_count": ray_count - hit_count,
        "mean_steps": float(np.mean(np.concatenate([view_map["steps"].ravel() for view_map in maps]))) if maps else 0.0,
    }


def label_grid_components(mask: np.ndarray) -> np.ndarray:
    labels = np.full(mask.shape, -1, dtype=np.int64)
    label = 0
    height, width = mask.shape
    for start_j in range(height):
        for start_i in range(width):
            if not mask[start_j, start_i] or labels[start_j, start_i] >= 0:
                continue
            labels[start_j, start_i] = label
            stack = [(start_j, start_i)]
            while stack:
                j, i = stack.pop()
                for dj, di in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nj, ni = j + dj, i + di
                    if 0 <= nj < height and 0 <= ni < width and mask[nj, ni] and labels[nj, ni] < 0:
                        labels[nj, ni] = label
                        stack.append((nj, ni))
            label += 1
    return labels


def build_ray_mesh(ray_bundle: Dict[str, Any], cfg: PipelineConfig, layer_height: float) -> Dict[str, np.ndarray]:
    vertices: List[np.ndarray] = []
    vertex_normals: List[np.ndarray] = []
    ray_uids: List[int] = []
    vertex_views: List[int] = []
    vertex_i: List[int] = []
    vertex_j: List[int] = []
    vertex_components: List[str] = []
    faces: List[List[int]] = []

    for view_map in ray_bundle["maps"]:
        camera = view_map["camera"]
        view_id = int(camera["view_id"])
        hit = view_map["hit"]
        points = view_map["points"]
        normals = view_map["normals"]
        labels = label_grid_components(hit)
        height, width = hit.shape
        index_map = np.full((height, width), -1, dtype=np.int64)
        for j in range(height):
            for i in range(width):
                if not hit[j, i]:
                    continue
                vertex_id = len(vertices)
                index_map[j, i] = vertex_id
                vertices.append(points[j, i])
                vertex_normals.append(normals[j, i])
                ray_uids.append(view_id * 1_000_000 + j * 1_000 + i)
                vertex_views.append(view_id)
                vertex_i.append(i)
                vertex_j.append(j)
                vertex_components.append(f"V{view_id:02d}-C{int(labels[j, i]):03d}")

        for j in range(height - 1):
            for i in range(width - 1):
                ids = [index_map[j, i], index_map[j, i + 1], index_map[j + 1, i], index_map[j + 1, i + 1]]
                if any(vertex_id < 0 for vertex_id in ids):
                    continue
                p00 = points[j, i]
                p10 = points[j, i + 1]
                p01 = points[j + 1, i]
                p11 = points[j + 1, i + 1]
                edge_lengths = [
                    float(np.linalg.norm(p10 - p00)),
                    float(np.linalg.norm(p01 - p00)),
                    float(np.linalg.norm(p11 - p10)),
                    float(np.linalg.norm(p11 - p01)),
                ]
                if max(edge_lengths) > cfg.max_triangle_edge:
                    continue
                triangles = [
                    ([ids[0], ids[1], ids[3]], [p00, p10, p11], [normals[j, i], normals[j, i + 1], normals[j + 1, i + 1]]),
                    ([ids[0], ids[3], ids[2]], [p00, p11, p01], [normals[j, i], normals[j + 1, i + 1], normals[j + 1, i]]),
                ]
                for face_ids, triangle_points, triangle_normals in triangles:
                    geometric_normal = np.cross(triangle_points[1] - triangle_points[0], triangle_points[2] - triangle_points[0])
                    normal_sum = np.sum(np.asarray(triangle_normals), axis=0)
                    if float(np.dot(geometric_normal, normal_sum)) < 0.0:
                        face_ids = [face_ids[0], face_ids[2], face_ids[1]]
                    faces.append(face_ids)

    vertex_array = np.asarray(vertices, dtype=float)
    normal_array = np.asarray(vertex_normals, dtype=float)
    normal_array /= np.maximum(np.linalg.norm(normal_array, axis=1, keepdims=True), 1.0e-12)
    face_array = np.asarray(faces, dtype=np.int64).reshape(-1, 3) if faces else np.zeros((0, 3), dtype=np.int64)
    return {
        "vertices": vertex_array,
        "vertex_normals": normal_array,
        "faces": face_array,
        "vertex_ray_uid": np.asarray(ray_uids, dtype=np.int64),
        "vertex_view": np.asarray(vertex_views, dtype=np.int64),
        "vertex_i": np.asarray(vertex_i, dtype=np.int64),
        "vertex_j": np.asarray(vertex_j, dtype=np.int64),
        "vertex_component": np.asarray(vertex_components, dtype="<U16"),
        "vertex_layer": layer_id_from_z(vertex_array[:, 2], layer_height),
    }
