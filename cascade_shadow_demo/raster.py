"""NumPy vectorized software rasterizer for depth and shaded camera buffers."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .math3d import Basis, project_perspective
from .scene import Scene


@dataclass
class RasterProjection:
    basis: Basis
    width: int
    height: int
    fov_y_deg: float | None = None
    ortho_bounds: tuple[float, float, float, float] | None = None
    near: float = 0.0

    @property
    def is_perspective(self) -> bool:
        return self.fov_y_deg is not None

    def project_coordinates(self, coords: np.ndarray) -> np.ndarray:
        if self.fov_y_deg is not None:
            return project_perspective(coords, self.width, self.height, self.fov_y_deg)
        if self.ortho_bounds is None:
            raise ValueError("Orthographic bounds are required for a light projection")
        left, right, bottom, top = self.ortho_bounds
        x = coords[..., 0]
        y = coords[..., 1]
        depth = coords[..., 2]
        pixel_x = (x - left) / max(right - left, 1e-12) * self.width
        pixel_y = (1.0 - (y - bottom) / max(top - bottom, 1e-12)) * self.height
        return np.stack((pixel_x, pixel_y, depth), axis=-1)

    def project(self, points: np.ndarray) -> np.ndarray:
        return self.project_coordinates(self.basis.coordinates(points))


@dataclass
class CameraRaster:
    depth: np.ndarray
    color: np.ndarray
    normal: np.ndarray


def _clip_triangle_near(coords: np.ndarray, near: float) -> np.ndarray:
    """Clip a camera-space triangle against the positive forward-depth near plane."""
    polygon = [np.asarray(point, dtype=np.float64) for point in coords]
    output: list[np.ndarray] = []

    def intersection(start: np.ndarray, end: np.ndarray) -> np.ndarray:
        denominator = float(end[2] - start[2])
        ratio = 0.0 if abs(denominator) < 1e-15 else (near - float(start[2])) / denominator
        return start + ratio * (end - start)

    for index in range(3):
        start = polygon[index]
        end = polygon[(index + 1) % 3]
        start_inside = float(start[2]) >= near
        end_inside = float(end[2]) >= near
        if end_inside:
            if not start_inside:
                output.append(intersection(start, end))
            output.append(end)
        elif start_inside:
            output.append(intersection(start, end))
    if not output:
        return np.empty((0, 3), dtype=np.float64)
    return np.asarray(output, dtype=np.float64)


def _rasterize_triangle(
    projection: RasterProjection,
    projected: np.ndarray,
    depth_buffer: np.ndarray,
    color_buffer: np.ndarray | None,
    normal_buffer: np.ndarray | None,
    face_color: np.ndarray | None,
    face_normal: np.ndarray | None,
) -> None:
    width = int(projection.width)
    height = int(projection.height)
    p0, p1, p2 = projected[0], projected[1], projected[2]
    x0, y0, d0 = float(p0[0]), float(p0[1]), float(p0[2])
    x1, y1, d1 = float(p1[0]), float(p1[1]), float(p1[2])
    x2, y2, d2 = float(p2[0]), float(p2[1]), float(p2[2])
    values = np.array([x0, y0, d0, x1, y1, d1, x2, y2, d2], dtype=np.float64)
    if not np.isfinite(values).all():
        return

    min_x = min(x0, x1, x2)
    max_x = max(x0, x1, x2)
    min_y = min(y0, y1, y2)
    max_y = max(y0, y1, y2)
    if max_x < 0.0 or min_x > width - 1.0 or max_y < 0.0 or min_y > height - 1.0:
        return
    x_min = max(0, int(np.floor(min_x)))
    x_max = min(width - 1, int(np.ceil(max_x)))
    y_min = max(0, int(np.floor(min_y)))
    y_max = min(height - 1, int(np.ceil(max_y)))
    if x_min > x_max or y_min > y_max:
        return

    denominator = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(denominator) < 1e-12:
        return

    x_grid = np.arange(x_min, x_max + 1, dtype=np.float64)[None, :] + 0.5
    y_grid = np.arange(y_min, y_max + 1, dtype=np.float64)[:, None] + 0.5
    weight0 = ((y1 - y2) * (x_grid - x2) + (x2 - x1) * (y_grid - y2)) / denominator
    weight1 = ((y2 - y0) * (x_grid - x2) + (x0 - x2) * (y_grid - y2)) / denominator
    weight2 = 1.0 - weight0 - weight1
    inside = (weight0 >= -1e-6) & (weight1 >= -1e-6) & (weight2 >= -1e-6)
    if not np.any(inside):
        return

    if projection.is_perspective:
        safe_d0 = max(d0, 1e-6)
        safe_d1 = max(d1, 1e-6)
        safe_d2 = max(d2, 1e-6)
        inverse_depth = weight0 / safe_d0 + weight1 / safe_d1 + weight2 / safe_d2
        interpolated_depth = 1.0 / np.maximum(inverse_depth, 1e-12)
    else:
        interpolated_depth = weight0 * d0 + weight1 * d1 + weight2 * d2

    depth_patch = depth_buffer[y_min : y_max + 1, x_min : x_max + 1]
    closer = inside & (interpolated_depth < depth_patch.astype(np.float64))
    if not np.any(closer):
        return
    depth_patch[closer] = interpolated_depth[closer].astype(np.float32)

    if color_buffer is not None and normal_buffer is not None and face_color is not None and face_normal is not None:
        color_patch = color_buffer[y_min : y_max + 1, x_min : x_max + 1]
        normal_patch = normal_buffer[y_min : y_max + 1, x_min : x_max + 1]
        color_patch[closer] = face_color.astype(np.float32)
        normal_patch[closer] = face_normal.astype(np.float32)


def rasterize_scene(
    scene: Scene,
    projection: RasterProjection,
    clear_color: tuple[float, float, float] | None = None,
    want_attributes: bool = False,
) -> np.ndarray | CameraRaster:
    width = int(projection.width)
    height = int(projection.height)
    depth_buffer = np.full((height, width), np.inf, dtype=np.float32)
    if want_attributes:
        clear = np.asarray(clear_color if clear_color is not None else (0.7, 0.77, 0.82), dtype=np.float32)
        color_buffer = np.tile(clear[None, None, :], (height, width, 1)).astype(np.float32)
        normal_buffer = np.zeros((height, width, 3), dtype=np.float32)
    else:
        color_buffer = None
        normal_buffer = None

    for mesh in scene.meshes:
        camera_coordinates = projection.basis.coordinates(mesh.vertices)
        for face_index, face in enumerate(mesh.faces):
            face_color = mesh.face_colors[face_index] if want_attributes else None
            face_normal = mesh.face_normals[face_index] if want_attributes else None

            if projection.is_perspective and projection.near > 0.0:
                clipped = _clip_triangle_near(camera_coordinates[face], projection.near)
                if clipped.shape[0] < 3:
                    continue
                for fan_index in range(1, clipped.shape[0] - 1):
                    triangle_coords = np.stack(
                        (clipped[0], clipped[fan_index], clipped[fan_index + 1]), axis=0
                    )
                    projected_triangle = projection.project_coordinates(triangle_coords)
                    _rasterize_triangle(
                        projection,
                        projected_triangle,
                        depth_buffer,
                        color_buffer,
                        normal_buffer,
                        face_color,
                        face_normal,
                    )
            else:
                projected_face = projection.project_coordinates(camera_coordinates[face])
                _rasterize_triangle(
                    projection,
                    projected_face,
                    depth_buffer,
                    color_buffer,
                    normal_buffer,
                    face_color,
                    face_normal,
                )

    if want_attributes:
        return CameraRaster(depth=depth_buffer, color=color_buffer, normal=normal_buffer)
    return depth_buffer
