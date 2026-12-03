"""Pinhole camera generation and vectorized ray-cast rendering."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .palette import color_palette_lut


VIEW_ALIASES: dict[str, str] = {
    "north": "north",
    "n": "north",
    "north_view": "north",
    "北": "north",
    "北向": "north",
    "北侧": "north",
    "北视角": "north",
    "south": "south",
    "s": "south",
    "south_view": "south",
    "南": "south",
    "南向": "south",
    "南侧": "south",
    "南视角": "south",
    "east": "east",
    "e": "east",
    "east_view": "east",
    "东": "east",
    "东向": "east",
    "东侧": "east",
    "东视角": "east",
    "west": "west",
    "w": "west",
    "west_view": "west",
    "西": "west",
    "西向": "west",
    "西侧": "west",
    "西视角": "west",
    "top": "top",
    "俯视": "top",
    "俯瞰": "top",
    "鸟瞰": "top",
    "overview": "overview",
    "overlook": "overview",
    "总览": "overview",
    "front": "south",
    "背面": "north",
    "rear": "north",
    "back": "north",
    "left": "west",
    "right": "east",
    "street_west": "street_west",
    "街西": "street_west",
    "街口": "street_west",
    "入口": "street_west",
    "street_east": "street_east",
    "街东": "street_east",
    "街尾": "street_east",
    "street_south": "street_south",
    "street_north": "street_north",
}


@dataclass
class RenderOutput:
    color_rgb: np.ndarray
    depth_m: np.ndarray
    valid_mask: np.ndarray
    object_id: np.ndarray
    material_id: np.ndarray
    hit_count: int


def canonical_view_names(values: Iterable[str]) -> list[str]:
    names: list[str] = []
    for raw in values:
        for token in re.split(r"[,，\s]+", str(raw)):
            token = token.strip()
            if not token:
                continue
            canonical = VIEW_ALIASES.get(token) or VIEW_ALIASES.get(token.lower())
            if canonical is None:
                raise ValueError(f"unsupported view name: {token}")
            names.append(canonical)
    return names


def make_camera(
    view_name: str,
    scene: dict[str, Any],
    *,
    width: int,
    height: int,
    fov_deg: float,
    near_clip_m: float,
    far_clip_m: float,
) -> dict[str, Any]:
    canonical = VIEW_ALIASES.get(view_name) or VIEW_ALIASES.get(view_name.lower())
    if canonical is None:
        raise ValueError(f"unsupported view name: {view_name}")
    bounds = scene["bounds_world"]
    center = np.asarray(
        [bounds["center_x"], bounds["center_y"], bounds["center_z"]], dtype=np.float64
    )
    radius = float(bounds["radius_m"])
    x_span = float(bounds["max_x"] - bounds["min_x"])
    z_span = float(bounds["max_z"] - bounds["min_z"])
    y_max = float(bounds["max_y"])
    axis = scene["street"]["axis"]
    distance = max(8.0, radius * 1.9)
    elevated_center = np.asarray([center[0], max(2.5, y_max * 0.55), center[2]])

    up_world = np.asarray([0.0, 1.0, 0.0])
    if canonical == "north":
        eye = center + np.asarray([0.0, y_max * 0.35 + 2.0, distance])
        target = elevated_center
    elif canonical == "south":
        eye = center + np.asarray([0.0, y_max * 0.35 + 2.0, -distance])
        target = elevated_center
    elif canonical == "east":
        eye = center + np.asarray([distance, y_max * 0.35 + 2.0, 0.0])
        target = elevated_center
    elif canonical == "west":
        eye = center + np.asarray([-distance, y_max * 0.35 + 2.0, 0.0])
        target = elevated_center
    elif canonical == "top":
        eye = center + np.asarray([0.0, max(distance, (max(x_span, z_span) * 0.7)), 0.0001])
        target = center
        up_world = np.asarray([0.0, 0.0, 1.0])
    elif canonical == "overview":
        eye = center + np.asarray([-0.8 * distance, 0.8 * distance, -0.8 * distance])
        target = elevated_center
    elif canonical in ("street_west", "street_east"):
        if axis == "EW":
            eye = np.asarray(
                [
                    float(bounds["min_x"]) - 3.0 if canonical == "street_west" else float(bounds["max_x"]) + 3.0,
                    max(1.7, min(2.2, y_max * 0.2)),
                    center[2],
                ]
            )
            target = np.asarray(
                [
                    float(bounds["max_x"]) if canonical == "street_west" else float(bounds["min_x"]),
                    eye[1],
                    center[2],
                ]
            )
        else:
            eye = np.asarray(
                [
                    center[0],
                    max(1.7, min(2.2, y_max * 0.2)),
                    float(bounds["min_z"]) - 3.0 if canonical == "street_west" else float(bounds["max_z"]) + 3.0,
                ]
            )
            target = np.asarray(
                [
                    center[0],
                    eye[1],
                    float(bounds["max_z"]) if canonical == "street_west" else float(bounds["min_z"]),
                ]
            )
    elif canonical in ("street_south", "street_north"):
        if axis == "EW":
            eye = np.asarray(
                [
                    center[0],
                    max(1.7, min(2.2, y_max * 0.2)),
                    float(bounds["min_z"]) - 3.0 if canonical == "street_south" else float(bounds["max_z"]) + 3.0,
                ]
            )
            target = np.asarray(
                [
                    center[0],
                    eye[1],
                    float(bounds["max_z"]) if canonical == "street_south" else float(bounds["min_z"]),
                ]
            )
        else:
            eye = np.asarray(
                [
                    float(bounds["min_x"]) - 3.0 if canonical == "street_south" else float(bounds["max_x"]) + 3.0,
                    max(1.7, min(2.2, y_max * 0.2)),
                    center[2],
                ]
            )
            target = np.asarray(
                [
                    float(bounds["max_x"]) if canonical == "street_south" else float(bounds["min_x"]),
                    eye[1],
                    center[2],
                ]
            )
    else:
        raise ValueError(f"unsupported view name: {view_name}")

    forward = _normalize(target - eye)
    right = _normalize(np.cross(_normalize(up_world), forward))
    if np.linalg.norm(right) < 1e-8:
        right = np.asarray([1.0, 0.0, 0.0])
    down = _normalize(np.cross(right, forward))

    fx = (0.5 * float(width)) / math.tan(math.radians(float(fov_deg)) / 2.0)
    fy = fx
    cx = float(width) / 2.0
    cy = float(height) / 2.0
    rotation_world_to_camera = np.stack([right, down, forward], axis=0)
    translation = -rotation_world_to_camera @ eye
    intrinsics = [[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]]
    extrinsics = np.concatenate(
        [rotation_world_to_camera, translation.reshape(3, 1)], axis=1
    )
    camera_id = f"CAM-{canonical.upper()}-{width}X{height}-FOV{float(fov_deg):.1f}"
    return {
        "schema_version": "1.0",
        "camera_id": camera_id,
        "view_name": canonical,
        "requested_view_name": view_name,
        "clip": {
            "near_m": round(float(near_clip_m), 6),
            "far_m": round(float(far_clip_m), 6),
        },
        "resolution": {"width": int(width), "height": int(height), "aspect": round(width / height, 6)},
        "fov_deg": round(float(fov_deg), 6),
        "fov_axis": "horizontal",
        "eye_world": _vector(eye),
        "look_at_world": _vector(target),
        "up_world": _vector(up_world),
        "basis_world": {
            "right": _vector(right),
            "down": _vector(down),
            "forward": _vector(forward),
        },
        "intrinsics": {
            "fx": round(float(fx), 9),
            "fy": round(float(fy), 9),
            "cx": round(float(cx), 9),
            "cy": round(float(cy), 9),
            "K": [[round(float(value), 9) for value in row] for row in intrinsics],
            "pixel_center_rule": "u=column+0.5, v=row+0.5",
        },
        "extrinsics": {
            "world_to_camera_Rt": [
                [round(float(value), 9) for value in row]
                for row in np.concatenate(
                    [rotation_world_to_camera, translation.reshape(3, 1)], axis=1
                )
            ],
            "camera_to_world_Rt": [
                [round(float(value), 9) for value in row]
                for row in np.concatenate(
                    [rotation_world_to_camera.T, eye.reshape(3, 1)], axis=1
                )
            ],
            "convention": "camera x right, y down, z forward; p_cam = R_wc * p_world + t",
        },
        "depth": {
            "unit": "metre",
            "semantics": "camera-space z distance from image plane (not Euclidean ray length)",
            "background_value": round(float(far_clip_m), 6),
            "valid_mask_required": True,
        },
        "scene_fingerprint": scene.get("scene_fingerprint"),
        "render_recipe": {
            "type": "pinhole_raycast",
            "view_name": canonical,
            "width": int(width),
            "height": int(height),
            "fov_deg": float(fov_deg),
            "near_m": float(near_clip_m),
            "far_m": float(far_clip_m),
        },
    }


def render_view(
    scene: dict[str, Any],
    camera: dict[str, Any],
    *,
    chunk_rows: int = 64,
) -> RenderOutput:
    width = int(camera["resolution"]["width"])
    height = int(camera["resolution"]["height"])
    fx = float(camera["intrinsics"]["fx"])
    fy = float(camera["intrinsics"]["fy"])
    cx = float(camera["intrinsics"]["cx"])
    cy = float(camera["intrinsics"]["cy"])
    near = float(camera["clip"]["near_m"])
    far = float(camera["clip"]["far_m"])
    eye = _dict_vector(camera["eye_world"])
    right = _dict_vector(camera["basis_world"]["right"])
    down = _dict_vector(camera["basis_world"]["down"])
    forward = _dict_vector(camera["basis_world"]["forward"])

    blocks = scene["blocks"]
    zones = scene["ground_zones"]
    lut = color_palette_lut()
    color = np.zeros((height, width, 3), dtype=np.uint8)
    depth = np.full((height, width), float(far), dtype=np.float32)
    valid = np.zeros((height, width), dtype=bool)
    object_id = np.full((height, width), -1, dtype=np.int32)
    material_ids = np.zeros((height, width), dtype=np.int16)
    hit_count = 0

    for row_start in range(0, height, max(1, chunk_rows)):
        row_end = min(height, row_start + max(1, chunk_rows))
        rows = np.arange(row_start, row_end, dtype=np.float64) + 0.5
        cols = np.arange(width, dtype=np.float64) + 0.5
        uu, vv = np.meshgrid(cols, rows)
        directions = (
            forward[None, None, :]
            + ((uu - cx) / fx)[:, :, None] * right[None, None, :]
            + ((vv - cy) / fy)[:, :, None] * down[None, None, :]
        )
        norms = np.linalg.norm(directions, axis=2, keepdims=True)
        directions = directions / np.maximum(norms, 1e-12)

        best_t = np.full(uu.shape, np.inf, dtype=np.float64)
        best_obj = np.full(uu.shape, -1, dtype=np.int32)
        best_mat = np.zeros(uu.shape, dtype=np.int16)
        best_z = np.full(uu.shape, np.inf, dtype=np.float64)

        for block in blocks:
            hit_t = _ray_box_intersection(
                eye,
                directions,
                _block_bounds(block),
            )
            update = (
                np.isfinite(hit_t)
                & (hit_t >= near)
                & (hit_t <= far)
                & (hit_t < best_t)
            )
            if np.any(update):
                best_t[update] = hit_t[update]
                best_obj[update] = int(block["object_index"])
                best_mat[update] = int(block["material_id"])

        ground_direction_y = directions[:, :, 1]
        parallel_ground = np.abs(ground_direction_y) < 1e-12
        ground_t = np.where(
            parallel_ground,
            np.inf,
            -eye[1] / np.where(parallel_ground, 1.0, ground_direction_y),
        )
        ground_valid = (
            (~parallel_ground)
            & np.isfinite(ground_t)
            & (ground_t >= near)
            & (ground_t <= far)
        )
        ground_wins = ground_valid & (ground_t < best_t)
        if np.any(ground_wins):
            ground_points = eye[None, None, :] + ground_t[:, :, None] * directions
            ground_x = ground_points[:, :, 0]
            ground_z = ground_points[:, :, 2]
            zone_result = _ground_zone_at(ground_x, ground_z, zones)
            ground_on_zone = (zone_result["object_index"] >= 0) & ground_wins
            if np.any(ground_on_zone):
                best_t[ground_on_zone] = ground_t[ground_on_zone]
                best_obj[ground_on_zone] = zone_result["object_index"][ground_on_zone]
                best_mat[ground_on_zone] = zone_result["material_id"][ground_on_zone]

        finite = np.isfinite(best_t) & (best_t >= near) & (best_t <= far)
        best_z = best_t * np.sum(directions * forward[None, None, :], axis=2)
        depth_chunk = np.where(finite, best_z, far).astype(np.float32)
        valid_chunk = finite
        color_chunk = lut[np.clip(best_mat, 0, lut.shape[0] - 1)]
        color_chunk[~valid_chunk] = np.asarray([24, 26, 30], dtype=np.uint8)
        depth[row_start:row_end] = depth_chunk
        valid[row_start:row_end] = valid_chunk
        object_id[row_start:row_end] = np.where(valid_chunk, best_obj, -1)
        material_ids[row_start:row_end] = np.where(valid_chunk, best_mat, 0)
        color[row_start:row_end] = color_chunk
        hit_count += int(np.count_nonzero(valid_chunk))

    return RenderOutput(
        color_rgb=color,
        depth_m=depth,
        valid_mask=valid,
        object_id=object_id,
        material_id=material_ids,
        hit_count=hit_count,
    )


def depth_metadata(camera: dict[str, Any], output: RenderOutput) -> dict[str, Any]:
    valid_depth = output.depth_m[output.valid_mask]
    return {
        "schema_version": "1.0",
        "view_name": camera["view_name"],
        "camera_id": camera["camera_id"],
        "file": "depth.npy",
        "array_dtype": "float32",
        "shape": [int(output.depth_m.shape[0]), int(output.depth_m.shape[1])],
        "depth_unit": "metre",
        "depth_semantics": "camera-space z distance along the camera forward axis",
        "near_clip_m": camera["clip"]["near_m"],
        "far_clip_m": camera["clip"]["far_m"],
        "background_value": float(camera["clip"]["far_m"]),
        "valid_mask": "valid_mask.npy (bool, true means a surface was hit inside clip range)",
        "object_id_map": "object_id.npy (int32 indexes into views/object_catalog.json; -1 background)",
        "statistics": {
            "hit_pixels": int(np.count_nonzero(output.valid_mask)),
            "total_pixels": int(output.depth_m.size),
            "min_valid_depth_m": round(float(valid_depth.min()), 6) if valid_depth.size else None,
            "max_valid_depth_m": round(float(valid_depth.max()), 6) if valid_depth.size else None,
        },
        "camera_record": "camera.json",
        "replay_without_regeneration": True,
    }


def object_id_catalog_file(scene: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "note": "object_id.npy 保存 object_index；-1 表示背景。",
        "objects": list(scene["objects"]),
    }


def _block_bounds(block: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    center = block["center"]
    size = block["size"]
    low = np.asarray(
        [
            center["x"] - size["x"] / 2.0,
            0.0,
            center["z"] - size["z"] / 2.0,
        ],
        dtype=np.float64,
    )
    high = np.asarray(
        [
            center["x"] + size["x"] / 2.0,
            float(size["y"]),
            center["z"] + size["z"] / 2.0,
        ],
        dtype=np.float64,
    )
    return low, high


def _ray_box_intersection(
    origin: np.ndarray,
    directions: np.ndarray,
    bounds: tuple[np.ndarray, np.ndarray],
) -> np.ndarray:
    low, high = bounds
    t_near = np.full(directions.shape[:2], -np.inf, dtype=np.float64)
    t_far = np.full(directions.shape[:2], np.inf, dtype=np.float64)
    valid = np.ones(directions.shape[:2], dtype=bool)
    for axis in range(3):
        direction = directions[:, :, axis]
        parallel = np.abs(direction) < 1e-12
        safe_direction = np.where(parallel, 1.0, direction)
        first = (low[axis] - origin[axis]) / safe_direction
        second = (high[axis] - origin[axis]) / safe_direction
        slab_low = np.minimum(first, second)
        slab_high = np.maximum(first, second)
        inside_parallel = (origin[axis] >= low[axis]) & (origin[axis] <= high[axis])
        slab_ok = np.where(parallel, inside_parallel, True)
        valid &= slab_ok
        t_near = np.where(slab_ok, np.maximum(t_near, slab_low), np.inf)
        t_far = np.where(slab_ok, np.minimum(t_far, slab_high), -np.inf)
    hit = valid & (t_near <= t_far) & (t_far > 0.0)
    return np.where(hit, t_near, np.inf)


def _ground_zone_at(
    x: np.ndarray,
    z: np.ndarray,
    zones: list[dict[str, Any]],
) -> dict[str, np.ndarray]:
    object_index = np.full(x.shape, -1, dtype=np.int32)
    material_id = np.zeros(x.shape, dtype=np.int16)
    priority = np.full(x.shape, -10**9, dtype=np.int32)
    for zone in zones:
        bounds = zone["bounds_xz"]
        inside = (
            (x >= float(bounds["min_x"]))
            & (x <= float(bounds["max_x"]))
            & (z >= float(bounds["min_z"]))
            & (z <= float(bounds["max_z"]))
        )
        z_priority = int(zone.get("priority", 0))
        update = inside & (z_priority > priority)
        if np.any(update):
            object_index[update] = int(zone["object_index"])
            material_id[update] = int(zone["material_id"])
            priority[update] = z_priority
    return {"object_index": object_index, "material_id": material_id, "priority": priority}


def _normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm < 1e-12:
        return np.asarray([0.0, 0.0, 0.0], dtype=np.float64)
    return np.asarray(vector, dtype=np.float64) / norm


def _vector(vector: np.ndarray) -> dict[str, float]:
    return {
        "x": round(float(vector[0]), 9),
        "y": round(float(vector[1]), 9),
        "z": round(float(vector[2]), 9),
    }


def _dict_vector(value: dict[str, float]) -> np.ndarray:
    return np.asarray([value["x"], value["y"], value["z"]], dtype=np.float64)

