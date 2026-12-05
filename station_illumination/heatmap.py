from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from .lighting import SurfaceComputation
from .physics import first_box_hit
from .util import EPS, normalize, round_float, round_vec, vec3


ATTRIBUTION_LABELS = {
    "fixture_coverage": "灯具覆盖不足",
    "soft_shadow": "软阴影衰减",
    "column_occlusion": "立柱遮挡",
}


@dataclass
class ViewFrame:
    viewpoint: dict[str, Any]
    direct_lux: np.ndarray
    unoccluded_lux: np.ndarray
    visibility_weight: np.ndarray
    valid_floor: np.ndarray
    column_occluded: np.ndarray
    world_x: np.ndarray
    world_y: np.ndarray
    threshold_lux: float


def camera_basis(viewpoint: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    eye = vec3(viewpoint["eye"])
    forward = normalize(vec3(viewpoint["look_at"]) - eye)
    right = normalize(np.cross(forward, vec3(viewpoint["up"])))
    camera_up = normalize(np.cross(right, forward))
    return forward, right, camera_up


def render_viewpoint(
    project: dict[str, Any],
    floor: SurfaceComputation,
    viewpoint: dict[str, Any],
) -> ViewFrame:
    config = project["analysis_config"]["heatmap"]
    width = int(viewpoint["image_width"])
    height = int(viewpoint["image_height"])
    threshold = float(viewpoint.get("boarding_threshold_lux", config["boarding_threshold_lux"]))
    eye = vec3(viewpoint["eye"])
    forward, right, camera_up = camera_basis(viewpoint)
    tan_half_x = float(np.tan(np.deg2rad(float(viewpoint["horizontal_fov_deg"]) * 0.5)))
    tan_half_y = tan_half_x * float(height) / float(width)
    pixel_x = (np.arange(width, dtype=np.float64) + 0.5) / float(width)
    pixel_y = (np.arange(height, dtype=np.float64) + 0.5) / float(height)
    ndc_x = (pixel_x * 2.0 - 1.0) * tan_half_x
    ndc_y = (1.0 - pixel_y * 2.0) * tan_half_y
    grid_x, grid_y = np.meshgrid(ndc_x, ndc_y)
    directions = (
        forward[None, None, :]
        + grid_x[:, :, None] * right[None, None, :]
        + grid_y[:, :, None] * camera_up[None, None, :]
    )
    directions /= np.linalg.norm(directions, axis=2, keepdims=True)
    ray_z = directions[:, :, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        t_floor = -eye[2] / ray_z
    floor_hit = (ray_z < -EPS) & (t_floor > EPS)
    world_x = eye[0] + directions[:, :, 0] * t_floor
    world_y = eye[1] + directions[:, :, 1] * t_floor
    station = project["station"]
    x_min = float(floor.mesh["origin"][0])
    y_min = float(floor.mesh["origin"][1])
    x_max = x_min + float(floor.mesh["length_x_m"])
    y_max = y_min + float(floor.mesh["width_y_m"])
    inside = (
        floor_hit
        & (world_x >= x_min)
        & (world_x <= x_max)
        & (world_y >= y_min)
        & (world_y <= y_max)
    )
    direct = np.zeros((height, width), dtype=np.float64)
    unoccluded = np.zeros_like(direct)
    visibility = np.zeros_like(direct)
    column_occluded = np.zeros((height, width), dtype=bool)
    for row in range(height):
        for col in range(width):
            if not bool(inside[row, col]):
                continue
            floor_point = np.asarray([world_x[row, col], world_y[row, col], 0.0], dtype=np.float64)
            floor_distance = float(np.linalg.norm(floor_point - eye))
            hit = first_box_hit(eye, floor_point, project["columns"])
            if hit is not None and hit.t < floor_distance:
                column_occluded[row, col] = True
                continue
            data = floor.point_data(floor_point)
            direct[row, col] = data["direct_lux"]
            unoccluded[row, col] = data["unoccluded_lux"]
            visibility[row, col] = data["visibility_weight"]
    valid = inside & ~column_occluded
    direct[column_occluded] = 0.0
    visibility[column_occluded] = 0.0
    if not bool(np.any(valid)):
        raise ValueError(f"viewpoint {viewpoint['id']} does not see the station floor")
    return ViewFrame(
        viewpoint=viewpoint,
        direct_lux=direct,
        unoccluded_lux=unoccluded,
        visibility_weight=visibility,
        valid_floor=valid,
        column_occluded=column_occluded,
        world_x=world_x,
        world_y=world_y,
        threshold_lux=threshold,
    )


def _components(mask: np.ndarray) -> list[np.ndarray]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components: list[np.ndarray] = []
    for row in range(height):
        for col in range(width):
            if not bool(mask[row, col]) or bool(visited[row, col]):
                continue
            queue: deque[tuple[int, int]] = deque([(row, col)])
            visited[row, col] = True
            pixels: list[tuple[int, int]] = []
            while queue:
                current_row, current_col = queue.popleft()
                pixels.append((current_row, current_col))
                for delta_row, delta_col in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    next_row = current_row + delta_row
                    next_col = current_col + delta_col
                    if (
                        0 <= next_row < height
                        and 0 <= next_col < width
                        and bool(mask[next_row, next_col])
                        and not bool(visited[next_row, next_col])
                    ):
                        visited[next_row, next_col] = True
                        queue.append((next_row, next_col))
            components.append(np.asarray(pixels, dtype=np.int64))
    return components


def _boundary_edges(component_pixels: np.ndarray, low_mask: np.ndarray) -> list[dict[str, Any]]:
    pixel_set = {(int(row), int(col)) for row, col in component_pixels}
    height, width = low_mask.shape
    edges: list[dict[str, Any]] = []
    for row, col in sorted(pixel_set):
        if row == 0 or (row - 1, col) not in pixel_set:
            edges.append({"pixel_start": [col, row], "pixel_end": [col + 1, row]})
        if row == height - 1 or (row + 1, col) not in pixel_set:
            edges.append({"pixel_start": [col, row + 1], "pixel_end": [col + 1, row + 1]})
        if col == 0 or (row, col - 1) not in pixel_set:
            edges.append({"pixel_start": [col, row], "pixel_end": [col, row + 1]})
        if col == width - 1 or (row, col + 1) not in pixel_set:
            edges.append({"pixel_start": [col + 1, row], "pixel_end": [col + 1, row + 1]})
    return edges


def _nearest_values(frame: ViewFrame, pixels: np.ndarray, key: str) -> np.ndarray:
    rows = pixels[:, 0]
    cols = pixels[:, 1]
    return np.asarray(getattr(frame, key)[rows, cols], dtype=np.float64)


def _component_attribution(
    project: dict[str, Any],
    frame: ViewFrame,
    pixels: np.ndarray,
) -> tuple[str, dict[str, Any]]:
    config = project["analysis_config"]
    rules = config["attribution"]
    threshold = frame.threshold_lux
    direct = _nearest_values(frame, pixels, "direct_lux")
    unoccluded = _nearest_values(frame, pixels, "unoccluded_lux")
    visibility = _nearest_values(frame, pixels, "visibility_weight")
    world_x = _nearest_values(frame, pixels, "world_x")
    world_y = _nearest_values(frame, pixels, "world_y")
    mean_unoccluded = float(np.mean(unoccluded))
    mean_visible = float(np.mean(direct))
    mean_visibility = float(np.mean(visibility))
    fully_occluded_fraction = float(np.mean(visibility <= 0.02))
    partially_occluded_fraction = float(np.mean((visibility > 0.02) & (visibility < 0.98)))
    column_rule = (
        fully_occluded_fraction >= 0.08
        or mean_visibility < 0.30
    )
    coverage_rule = mean_unoccluded < threshold
    soft_rule = (
        mean_unoccluded >= threshold
        and mean_visibility < 0.90
        and not column_rule
    )
    if column_rule:
        attribution = "column_occlusion"
    elif coverage_rule:
        attribution = "fixture_coverage"
    elif soft_rule:
        attribution = "soft_shadow"
    else:
        attribution = "fixture_coverage"
    centroid = np.asarray([float(np.mean(world_x)), float(np.mean(world_y)), 0.0])
    nearest_light = min(
        project["lights"],
        key=lambda light: float(
            np.linalg.norm(vec3(light["center"]) - centroid)
        ),
    )
    candidate_columns = sorted(
        project["columns"],
        key=lambda column: abs(
            float(column["center"][0]) - float(np.mean(world_x))
        ),
    )[:2]
    evidence = {
        "threshold_lux": round_float(threshold),
        "mean_direct_lux": round_float(mean_visible),
        "mean_unoccluded_lux": round_float(mean_unoccluded),
        "mean_visibility_weight": round_float(mean_visibility),
        "fully_occluded_fraction": round_float(fully_occluded_fraction),
        "partially_occluded_fraction": round_float(partially_occluded_fraction),
        "nearest_light_id": str(nearest_light["id"]),
        "nearest_light_distance_m": round_float(
            np.linalg.norm(vec3(nearest_light["center"]) - centroid)
        ),
        "candidate_occluder_ids": [str(column["id"]) for column in candidate_columns],
        "rule": {
            "fixture_coverage": rules["fixture_coverage_rule"],
            "soft_shadow": rules["soft_shadow_rule"],
            "column_occlusion": rules["column_occlusion_rule"],
        }[attribution],
        "attribution_label": ATTRIBUTION_LABELS[attribution],
    }
    return attribution, evidence


def analyze_low_segments(
    project: dict[str, Any],
    frame: ViewFrame,
    viewpoint_index: int,
) -> list[dict[str, Any]]:
    low_mask = frame.valid_floor & (frame.direct_lux < frame.threshold_lux)
    segments: list[dict[str, Any]] = []
    for component_index, pixels in enumerate(_components(low_mask)):
        direct = _nearest_values(frame, pixels, "direct_lux")
        world_x = _nearest_values(frame, pixels, "world_x")
        world_y = _nearest_values(frame, pixels, "world_y")
        attribution, evidence = _component_attribution(project, frame, pixels)
        row_min = int(np.min(pixels[:, 0]))
        row_max = int(np.max(pixels[:, 0]))
        col_min = int(np.min(pixels[:, 1]))
        col_max = int(np.max(pixels[:, 1]))
        boundary = _boundary_edges(pixels, low_mask)
        segments.append(
            {
                "id": f"{frame.viewpoint['id']}-S{component_index + 1:03d}",
                "viewpoint_id": str(frame.viewpoint["id"]),
                "pixel_count": int(pixels.shape[0]),
                "pixel_bbox": {
                    "x_min": col_min,
                    "y_min": row_min,
                    "x_max": col_max + 1,
                    "y_max": row_max + 1,
                },
                "world_bbox_m": {
                    "x_min": round_float(np.min(world_x)),
                    "x_max": round_float(np.max(world_x)),
                    "y_min": round_float(np.min(world_y)),
                    "y_max": round_float(np.max(world_y)),
                },
                "centroid_world_m": [
                    round_float(np.mean(world_x)),
                    round_float(np.mean(world_y)),
                    0.0,
                ],
                "min_lux": round_float(np.min(direct)),
                "mean_lux": round_float(np.mean(direct)),
                "attribution": attribution,
                "attribution_label": ATTRIBUTION_LABELS[attribution],
                "evidence": evidence,
                "iso_boundary_pixel_edges": boundary,
            }
        )
    for component_index, pixels in enumerate(_components(frame.column_occluded)):
        world_x = _nearest_values(frame, pixels, "world_x")
        world_y = _nearest_values(frame, pixels, "world_y")
        row_min = int(np.min(pixels[:, 0]))
        row_max = int(np.max(pixels[:, 0]))
        col_min = int(np.min(pixels[:, 1]))
        col_max = int(np.max(pixels[:, 1]))
        centroid = np.asarray([float(np.mean(world_x)), float(np.mean(world_y)), 0.0])
        nearest_columns = sorted(
            project["columns"],
            key=lambda column: float(
                np.linalg.norm(vec3(column["center"]) - centroid)
            ),
        )[:2]
        segment_number = len(segments) + 1
        segments.append(
            {
                "id": f"{frame.viewpoint['id']}-S{segment_number:03d}",
                "viewpoint_id": str(frame.viewpoint["id"]),
                "pixel_count": int(pixels.shape[0]),
                "pixel_bbox": {
                    "x_min": col_min,
                    "y_min": row_min,
                    "x_max": col_max + 1,
                    "y_max": row_max + 1,
                },
                "world_bbox_m": {
                    "x_min": round_float(np.min(world_x)),
                    "x_max": round_float(np.max(world_x)),
                    "y_min": round_float(np.min(world_y)),
                    "y_max": round_float(np.max(world_y)),
                },
                "centroid_world_m": round_vec(centroid),
                "min_lux": 0.0,
                "mean_lux": 0.0,
                "attribution": "column_occlusion",
                "attribution_label": ATTRIBUTION_LABELS["column_occlusion"],
                "evidence": {
                    "threshold_lux": round_float(frame.threshold_lux),
                    "mean_direct_lux": 0.0,
                    "mean_unoccluded_lux": 0.0,
                    "mean_visibility_weight": 0.0,
                    "fully_occluded_fraction": 1.0,
                    "partially_occluded_fraction": 0.0,
                    "nearest_light_id": None,
                    "nearest_light_distance_m": None,
                    "candidate_occluder_ids": [
                        str(column["id"]) for column in nearest_columns
                    ],
                    "rule": "observer_ray_intersects_column_before_floor",
                    "attribution_label": ATTRIBUTION_LABELS["column_occlusion"],
                },
                "iso_boundary_pixel_edges": _boundary_edges(
                    pixels,
                    frame.column_occluded,
                ),
            }
        )
    return segments


def frame_to_json(frame: ViewFrame) -> dict[str, Any]:
    direct = np.where(frame.valid_floor, frame.direct_lux, np.nan)
    unoccluded = np.where(frame.valid_floor, frame.unoccluded_lux, np.nan)
    visibility = np.where(frame.valid_floor, frame.visibility_weight, np.nan)

    def array_value(item: Any) -> float | None:
        if not np.isfinite(item):
            return None
        return round_float(item)

    return {
        "viewpoint_id": str(frame.viewpoint["id"]),
        "threshold_lux": round_float(frame.threshold_lux),
        "image_width": int(frame.viewpoint["image_width"]),
        "image_height": int(frame.viewpoint["image_height"]),
        "valid_floor_mask": frame.valid_floor.astype(int).tolist(),
        "column_occluded_mask": frame.column_occluded.astype(int).tolist(),
        "illuminance_lux": [
            [array_value(item) for item in row]
            for row in direct
        ],
        "unoccluded_lux": [
            [array_value(item) for item in row]
            for row in unoccluded
        ],
        "visibility_weight": [
            [array_value(item) for item in row]
            for row in visibility
        ],
        "below_threshold_mask": (
            frame.valid_floor & (frame.direct_lux < frame.threshold_lux)
        ).astype(int).tolist(),
    }
