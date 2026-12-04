from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .camera import Camera
from .damage import DamageCoverage
from .sample import DamageMarker, LayerMesh


@dataclass
class RenderMesh:
    name: str
    vertices: np.ndarray
    normals: np.ndarray
    triangles: np.ndarray
    color: np.ndarray
    grid_edge_pairs: np.ndarray | None = None


def grid_edge_pairs(grid_size: int) -> np.ndarray:
    pairs: list[tuple[int, int]] = []
    for i in range(grid_size):
        for j in range(grid_size - 1):
            pairs.append((i * grid_size + j, i * grid_size + j + 1))
    for i in range(grid_size - 1):
        for j in range(grid_size):
            pairs.append((i * grid_size + j, (i + 1) * grid_size + j))
    return np.asarray(pairs, dtype=np.int64)


def mesh_from_lod_level(layer: LayerMesh, level: Any) -> RenderMesh:
    return RenderMesh(
        name=layer.name,
        vertices=level.vertices,
        normals=level.normals,
        triangles=level.triangles,
        color=layer.color,
        grid_edge_pairs=grid_edge_pairs(level.coarse_grid_size),
    )


def _background(image_cfg: dict[str, Any], height: int, width: int) -> np.ndarray:
    top = np.asarray(image_cfg.get("background_top", [18, 26, 42]), dtype=np.float64)
    bottom = np.asarray(image_cfg.get("background_bottom", [7, 10, 18]), dtype=np.float64)
    t = np.linspace(0.0, 1.0, height, dtype=np.float64)[:, None, None]
    background = top[None, None, :] * (1.0 - t) + bottom[None, None, :] * t
    return np.broadcast_to(background, (height, width, 3)).copy()


def _shade_vertices(normals: np.ndarray, color: np.ndarray, image_cfg: dict[str, Any]) -> np.ndarray:
    light = np.asarray(image_cfg.get("light_direction", [0.35, -0.45, 0.82]), dtype=np.float64)
    light /= max(np.linalg.norm(light), 1e-12)
    normal_lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    safe_normals = normals / np.maximum(normal_lengths, 1e-12)
    diffuse = np.abs(safe_normals @ light)
    ambient = float(image_cfg.get("ambient", 0.42))
    diffuse_strength = float(image_cfg.get("diffuse", 0.72))
    shade = ambient + diffuse_strength * diffuse
    return np.clip(color[None, :].astype(np.float64) * shade[:, None], 0.0, 255.0)


def _rasterize_triangles(
    image: np.ndarray,
    depth_buffer: np.ndarray,
    camera: Camera,
    mesh: RenderMesh,
    vertex_colors: np.ndarray,
) -> None:
    height, width = depth_buffer.shape
    screen, view_depth = camera.project_points(mesh.vertices)
    if np.any(view_depth <= camera.near):
        # The designed sequence stays in front of the near plane; skipping a
        # pathological triangle keeps the kernel numerically well-defined.
        valid_triangles = view_depth[mesh.triangles].min(axis=1) > camera.near
        triangles = mesh.triangles[valid_triangles]
    else:
        triangles = mesh.triangles

    for triangle in triangles:
        p0 = screen[triangle[0]]
        p1 = screen[triangle[1]]
        p2 = screen[triangle[2]]
        z0 = float(view_depth[triangle[0]])
        z1 = float(view_depth[triangle[1]])
        z2 = float(view_depth[triangle[2]])

        x_min = max(0, int(np.floor(min(p0[0], p1[0], p2[0]))))
        x_max = min(width - 1, int(np.ceil(max(p0[0], p1[0], p2[0]))))
        y_min = max(0, int(np.floor(min(p0[1], p1[1], p2[1]))))
        y_max = min(height - 1, int(np.ceil(max(p0[1], p1[1], p2[1]))))
        if x_max < x_min or y_max < y_min:
            continue

        pixel_x = np.arange(x_min, x_max + 1, dtype=np.float64)[None, :] + 0.5
        pixel_y = np.arange(y_min, y_max + 1, dtype=np.float64)[:, None] + 0.5
        denominator = (p1[1] - p2[1]) * (p0[0] - p2[0]) + (p2[0] - p1[0]) * (p0[1] - p2[1])
        if abs(denominator) < 1e-12:
            continue
        weight0 = ((p1[1] - p2[1]) * (pixel_x - p2[0]) + (p2[0] - p1[0]) * (pixel_y - p2[1])) / denominator
        weight1 = ((p2[1] - p0[1]) * (pixel_x - p2[0]) + (p0[0] - p2[0]) * (pixel_y - p2[1])) / denominator
        weight2 = 1.0 - weight0 - weight1
        inside = (weight0 >= -1e-6) & (weight1 >= -1e-6) & (weight2 >= -1e-6)
        if not np.any(inside):
            continue

        inverse_depth = weight0 / z0 + weight1 / z1 + weight2 / z2
        pixel_depth = 1.0 / np.maximum(inverse_depth, 1e-12)
        y_indices, x_indices = np.mgrid[y_min : y_max + 1, x_min : x_max + 1]
        current_depth = depth_buffer[y_indices, x_indices]
        visible = inside & (pixel_depth < current_depth)
        if not np.any(visible):
            continue

        perspective_weights = np.stack(
            [
                (weight0 / z0) / np.maximum(inverse_depth, 1e-12),
                (weight1 / z1) / np.maximum(inverse_depth, 1e-12),
                (weight2 / z2) / np.maximum(inverse_depth, 1e-12),
            ],
            axis=-1,
        )
        shaded = (
            perspective_weights[..., 0:1] * vertex_colors[triangle[0]][None, None, :]
            + perspective_weights[..., 1:2] * vertex_colors[triangle[1]][None, None, :]
            + perspective_weights[..., 2:3] * vertex_colors[triangle[2]][None, None, :]
        )
        depth_buffer[y_indices[visible], x_indices[visible]] = pixel_depth[visible]
        image[y_indices[visible], x_indices[visible], :] = shaded[visible]


def _plot_line_pixels(
    image: np.ndarray,
    depth_buffer: np.ndarray | None,
    camera: Camera,
    start_screen: np.ndarray,
    end_screen: np.ndarray,
    start_depth: float,
    end_depth: float,
    color: np.ndarray,
    depth_bias: float = 0.02,
) -> None:
    height, width = image.shape[:2]
    x0 = int(round(float(start_screen[0])))
    y0 = int(round(float(start_screen[1])))
    x1 = int(round(float(end_screen[0])))
    y1 = int(round(float(end_screen[1])))
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    step_x = 1 if x0 < x1 else -1
    step_y = 1 if y0 < y1 else -1
    error = dx - dy
    x, y = x0, y0
    segment_x = float(end_screen[0] - start_screen[0])
    segment_y = float(end_screen[1] - start_screen[1])
    segment_length_sq = max(segment_x**2 + segment_y**2, 1e-12)
    safe_start_depth = max(float(start_depth), 1e-8)
    safe_end_depth = max(float(end_depth), 1e-8)

    while True:
        if 0 <= x < width and 0 <= y < height:
            center_x = x + 0.5
            center_y = y + 0.5
            parameter = (
                (center_x - start_screen[0]) * segment_x
                + (center_y - start_screen[1]) * segment_y
            ) / segment_length_sq
            parameter = float(np.clip(parameter, 0.0, 1.0))
            inverse_depth = (1.0 - parameter) / safe_start_depth + parameter / safe_end_depth
            line_depth = 1.0 / max(inverse_depth, 1e-12)
            if depth_buffer is None or line_depth <= float(depth_buffer[y, x]) + depth_bias:
                image[y, x, :] = color
        if x == x1 and y == y1:
            break
        twice_error = 2 * error
        if twice_error > -dy:
            error -= dy
            x += step_x
        if twice_error < dx:
            error += dx
            y += step_y


def _draw_grid_edges(image: np.ndarray, depth_buffer: np.ndarray, camera: Camera, mesh: RenderMesh, cfg: dict[str, Any]) -> None:
    if mesh.grid_edge_pairs is None or len(mesh.grid_edge_pairs) == 0:
        return
    screen, view_depth = camera.project_points(mesh.vertices)
    color = np.asarray(cfg.get("grid_line_color", [18, 26, 38]), dtype=np.float64)
    bias = float(cfg.get("edge_depth_bias", 0.02))
    for start_id, end_id in mesh.grid_edge_pairs:
        if view_depth[start_id] <= camera.near or view_depth[end_id] <= camera.near:
            continue
        _plot_line_pixels(
            image,
            depth_buffer,
            camera,
            screen[start_id],
            screen[end_id],
            float(view_depth[start_id]),
            float(view_depth[end_id]),
            color,
            bias,
        )


def render_scene(
    camera: Camera,
    meshes: list[RenderMesh],
    image_cfg: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    height, width = camera.height, camera.width
    image = _background(image_cfg, height, width)
    depth_buffer = np.full((height, width), np.inf, dtype=np.float32)
    for mesh in meshes:
        vertex_colors = _shade_vertices(mesh.normals, mesh.color, image_cfg)
        _rasterize_triangles(image, depth_buffer, camera, mesh, vertex_colors)
    for mesh in meshes:
        _draw_grid_edges(image, depth_buffer, camera, mesh, image_cfg)
    return np.clip(np.round(image), 0, 255).astype(np.uint8), depth_buffer


def _blend_overlay_pixel(overlay: np.ndarray, y: int, x: int, color: np.ndarray, alpha: float) -> None:
    old_alpha = overlay[y, x, 3].astype(np.float64) / 255.0
    new_alpha = float(np.clip(alpha, 0.0, 1.0))
    out_alpha = new_alpha + old_alpha * (1.0 - new_alpha)
    if out_alpha <= 0:
        return
    old_rgb = overlay[y, x, :3].astype(np.float64)
    overlay[y, x, :3] = np.clip(
        (color.astype(np.float64) * new_alpha + old_rgb * old_alpha * (1.0 - new_alpha)) / out_alpha,
        0,
        255,
    ).astype(np.uint8)
    overlay[y, x, 3] = int(round(out_alpha * 255))


def _draw_thick_segment_overlay(
    overlay: np.ndarray,
    start: np.ndarray,
    end: np.ndarray,
    width_px: float,
    color: np.ndarray,
    alpha: float = 255.0,
) -> None:
    height, width = overlay.shape[:2]
    radius = width_px * 0.5
    x_min = max(0, int(np.floor(min(start[0], end[0]) - radius - 1)))
    x_max = min(width - 1, int(np.ceil(max(start[0], end[0]) + radius + 1)))
    y_min = max(0, int(np.floor(min(start[1], end[1]) - radius - 1)))
    y_max = min(height - 1, int(np.ceil(max(start[1], end[1]) + radius + 1)))
    if x_max < x_min or y_max < y_min:
        return
    pixel_x = np.arange(x_min, x_max + 1, dtype=np.float64)[None, :] + 0.5
    pixel_y = np.arange(y_min, y_max + 1, dtype=np.float64)[:, None] + 0.5
    segment = end - start
    segment_length_sq = float(segment @ segment)
    if segment_length_sq < 1e-12:
        distance = np.sqrt((pixel_x - start[0]) ** 2 + (pixel_y - start[1]) ** 2)
    else:
        projection = np.clip(
            ((pixel_x - start[0]) * segment[0] + (pixel_y - start[1]) * segment[1]) / segment_length_sq,
            0.0,
            1.0,
        )
        closest_x = start[0] + projection * segment[0]
        closest_y = start[1] + projection * segment[1]
        distance = np.sqrt((pixel_x - closest_x) ** 2 + (pixel_y - closest_y) ** 2)
    coverage = np.clip(radius + 0.65 - distance, 0.0, 1.0)
    alpha_value = coverage * (alpha / 255.0)
    y_grid, x_grid = np.mgrid[y_min : y_max + 1, x_min : x_max + 1]
    for y, x, local_alpha in zip(y_grid.ravel(), x_grid.ravel(), alpha_value.ravel()):
        if local_alpha > 0.01:
            _blend_overlay_pixel(overlay, int(y), int(x), color, float(local_alpha))


def render_damage_overlay(
    camera: Camera,
    layer: LayerMesh,
    marker: DamageMarker,
    coverage: DamageCoverage,
    damage_cfg: dict[str, Any],
) -> np.ndarray:
    height, width = camera.height, camera.width
    overlay = np.zeros((height, width, 4), dtype=np.uint8)
    fill_color = np.asarray(damage_cfg.get("fill_color", [255, 74, 48]), dtype=np.uint8)
    outline_color = np.asarray(damage_cfg.get("outline_color", [255, 226, 92]), dtype=np.uint8)
    center_color = np.asarray(damage_cfg.get("center_color", [255, 255, 255]), dtype=np.uint8)
    fill_alpha = float(damage_cfg.get("fill_alpha", 0.30))

    screen, _ = camera.project_points(layer.vertices)
    for triangle_index in coverage.covered_triangle_indices:
        triangle = layer.triangles[triangle_index]
        p_screen = screen[triangle]
        x_min = max(0, int(np.floor(p_screen[:, 0].min())))
        x_max = min(width - 1, int(np.ceil(p_screen[:, 0].max())))
        y_min = max(0, int(np.floor(p_screen[:, 1].min())))
        y_max = min(height - 1, int(np.ceil(p_screen[:, 1].max())))
        if x_max < x_min or y_max < y_min:
            continue
        pixel_x = np.arange(x_min, x_max + 1, dtype=np.float64)[None, :] + 0.5
        pixel_y = np.arange(y_min, y_max + 1, dtype=np.float64)[:, None] + 0.5
        p0, p1, p2 = p_screen
        denominator = (p1[1] - p2[1]) * (p0[0] - p2[0]) + (p2[0] - p1[0]) * (p0[1] - p2[1])
        if abs(denominator) < 1e-12:
            continue
        w0 = ((p1[1] - p2[1]) * (pixel_x - p2[0]) + (p2[0] - p1[0]) * (pixel_y - p2[1])) / denominator
        w1 = ((p2[1] - p0[1]) * (pixel_x - p2[0]) + (p0[0] - p2[0]) * (pixel_y - p2[1])) / denominator
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & ((1.0 - w0 - w1) >= -1e-6)
        y_grid, x_grid = np.mgrid[y_min : y_max + 1, x_min : x_max + 1]
        for y, x in zip(y_grid[inside].ravel(), x_grid[inside].ravel()):
            _blend_overlay_pixel(overlay, int(y), int(x), fill_color, fill_alpha)

    marker_depth = camera.view_depth_at(marker.center_xyz)
    scale = camera.projection_scale_px_per_world(marker_depth)
    outline_width = max(
        float(damage_cfg.get("min_outline_width_px", 2.2)),
        float(damage_cfg.get("outline_width_world", 0.055)) * scale,
    )
    glow_width = outline_width + float(damage_cfg.get("glow_width_extra_px", 2.0))
    boundary_positions = layer.vertices[coverage.boundary_edges]
    boundary_projected, _ = camera.project_points(boundary_positions.reshape(-1, 3))
    boundary_screen = boundary_projected.reshape(-1, 2, 2)
    glow_color = np.asarray([255, 92, 42], dtype=np.uint8)
    for edge_index in range(boundary_screen.shape[0]):
        start, end = boundary_screen[edge_index]
        _draw_thick_segment_overlay(overlay, start, end, glow_width, glow_color, alpha=150)
    for edge_index in range(boundary_screen.shape[0]):
        start, end = boundary_screen[edge_index]
        _draw_thick_segment_overlay(overlay, start, end, outline_width, outline_color, alpha=255)

    center_screen, _ = camera.project_points(marker.center_xyz[None, :])
    center = center_screen[0]
    radius_px = max(3.0, min(8.0, 0.08 * scale))
    for angle in np.linspace(0.0, 2.0 * np.pi, 24, endpoint=False):
        next_angle = angle + 2.0 * np.pi / 24.0
        start = center + radius_px * np.asarray([np.cos(angle), np.sin(angle)])
        end = center + radius_px * np.asarray([np.cos(next_angle), np.sin(next_angle)])
        _draw_thick_segment_overlay(overlay, start, end, 1.6, center_color, alpha=230)
    return overlay


def composite_overlay(base_rgb: np.ndarray, overlay_rgba: np.ndarray) -> np.ndarray:
    base = base_rgb.astype(np.float64)
    alpha = overlay_rgba[:, :, 3:4].astype(np.float64) / 255.0
    overlay_rgb = overlay_rgba[:, :, :3].astype(np.float64)
    composite = base * (1.0 - alpha) + overlay_rgb * alpha
    return np.clip(np.round(composite), 0, 255).astype(np.uint8)
