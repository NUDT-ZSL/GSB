"""Deterministic multi-view road/facility sample generator.

The generator deliberately separates construction truth from the observed
photographs.  Cameras only see the corrupted photographs plus the masks and
reference images that a production job would ship alongside them.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    DEFAULT_ATLAS_SIZE,
    DEFAULT_IMAGE_SIZE,
    DEFAULT_SEED,
    DEFAULT_VIEW_COUNT,
    MARKING_NAMES,
    SCHEMA_VERSION,
    WORLD_X_MAX,
    WORLD_X_MIN,
    WORLD_Y_MAX,
    WORLD_Y_MIN,
    ROAD_WORLD_Y_MAX,
)
from .geometry import SurfaceLayout, sample_bilinear, sample_nearest
from .io import atomic_output, save_npy, save_png, write_json


def _normalize(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    if length < 1e-12:
        raise ValueError("Degenerate direction")
    return vector / length


def _camera_pose(
    view_id: str,
    position: list[float],
    target: list[float],
    width: int,
    height: int,
    fov_degrees: float,
    path: str,
) -> dict[str, Any]:
    position_array = np.asarray(position, dtype=np.float64)
    target_array = np.asarray(target, dtype=np.float64)
    forward = _normalize(target_array - position_array)
    right = _normalize(np.cross(forward, np.array([0.0, 0.0, 1.0])))
    up = _normalize(np.cross(right, forward))
    rotation_cw = np.stack([right, -up, forward], axis=1)
    rotation_wc = rotation_cw.T
    translation_wc = -rotation_wc @ position_array
    extrinsics = np.eye(4, dtype=np.float64)
    extrinsics[:3, :3] = rotation_wc
    extrinsics[:3, 3] = translation_wc
    focal = (height / 2.0) / math.tan(math.radians(fov_degrees) / 2.0)
    intrinsics = np.array(
        [
            [focal, 0.0, (width - 1) / 2.0],
            [0.0, focal, (height - 1) / 2.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    return {
        "view_id": view_id,
        "width": width,
        "height": height,
        "fov_degrees": fov_degrees,
        "intrinsics": intrinsics.round(9).tolist(),
        "extrinsics": extrinsics.round(9).tolist(),
        "position": position_array.round(9).tolist(),
        "target": target_array.round(9).tolist(),
        "source_file": path,
    }


def _camera_matrices(
    metadata: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int, int]:
    k = np.asarray(metadata["intrinsics"], dtype=np.float64)
    extrinsic = np.asarray(metadata["extrinsics"], dtype=np.float64)
    position = np.asarray(metadata["position"], dtype=np.float64)
    rotation_cw = extrinsic[:3, :3].T
    return k, extrinsic, rotation_cw, int(metadata["width"]), int(metadata["height"])


def _render_atlas_view(
    metadata: dict[str, Any],
    layout: SurfaceLayout,
    atlas_rgb: np.ndarray,
    extra_rgb: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    k, extrinsic, rotation_cw, width, height = _camera_matrices(metadata)
    position = np.asarray(metadata["position"], dtype=np.float64)
    vv, uu = np.indices((height, width), dtype=np.float64)
    u = uu + 0.5
    v = vv + 0.5
    x = (u - k[0, 2]) / k[0, 0]
    y = (v - k[1, 2]) / k[1, 1]
    directions = np.stack([x, y, np.ones_like(x)], axis=-1) @ rotation_cw.T
    dz = directions[..., 2]
    valid = np.abs(dz) > 1e-8
    t = np.where(valid, -position[2] / np.where(valid, dz, 1.0), np.inf)
    valid &= t > 0.0
    world = position + directions * t[..., None]
    valid &= layout.inside_world(world)
    ax, ay = layout.world_to_atlas(world)
    rgb = sample_bilinear(atlas_rgb, ax, ay, valid)
    if extra_rgb is not None:
        extra = sample_bilinear(extra_rgb, ax, ay, valid)
        if extra.ndim == 2:
            extra = extra[..., None]
        rgb = rgb + extra
    sky = np.stack(
        [
            0.012 + 0.018 * (1.0 - vv / max(height - 1, 1)),
            0.018 + 0.024 * (1.0 - vv / max(height - 1, 1)),
            0.025 + 0.030 * (1.0 - vv / max(height - 1, 1)),
        ],
        axis=-1,
    )
    result = np.where(valid[..., None], rgb, sky)
    return np.clip(result, 0.0, 1.0), valid


def _mask_atlas_view(
    metadata: dict[str, Any], layout: SurfaceLayout, atlas_mask: np.ndarray
) -> np.ndarray:
    k, extrinsic, rotation_cw, width, height = _camera_matrices(metadata)
    position = np.asarray(metadata["position"], dtype=np.float64)
    vv, uu = np.indices((height, width), dtype=np.float64)
    x = (uu + 0.5 - k[0, 2]) / k[0, 0]
    y = (vv + 0.5 - k[1, 2]) / k[1, 1]
    directions = np.stack([x, y, np.ones_like(x)], axis=-1) @ rotation_cw.T
    dz = directions[..., 2]
    valid = np.abs(dz) > 1e-8
    t = np.where(valid, -position[2] / np.where(valid, dz, 1.0), np.inf)
    valid &= t > 0.0
    world = position + directions * t[..., None]
    valid &= layout.inside_world(world)
    ax, ay = layout.world_to_atlas(world)
    return sample_nearest(atlas_mask, ax, ay, valid)


def _box_blur(array: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return array.copy()
    result = array.astype(np.float64)
    for axis in (0, 1):
        pad = [(0, 0)] * result.ndim
        pad[axis] = (radius, radius)
        padded = np.pad(result, pad, mode="edge")
        result = sum(
            np.take(
                padded,
                np.arange(offset, offset + result.shape[axis]),
                axis=axis,
            )
            for offset in range(2 * radius + 1)
        ) / float(2 * radius + 1)
    return result


def _soft_blur_rgb(image: np.ndarray, rounds: int = 1) -> np.ndarray:
    result = image.astype(np.float64)
    for _ in range(rounds):
        padded = np.pad(result, ((1, 1), (1, 1), (0, 0)), mode="edge")
        result = (
            padded[:-2, 1:-1] * 1.0
            + padded[2:, 1:-1] * 1.0
            + padded[1:-1, :-2] * 1.0
            + padded[1:-1, 2:] * 1.0
            + padded[1:-1, 1:-1] * 4.0
        ) / 8.0
    return result


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    result = np.asarray(mask, dtype=bool).copy()
    for _ in range(radius):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        grown = np.zeros_like(result)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                grown |= padded[1 + dy : 1 + dy + result.shape[0], 1 + dx : 1 + dx + result.shape[1]]
        result = grown
    return result


def _draw_markings(layout: SurfaceLayout) -> np.ndarray:
    labels = np.zeros((layout.height, layout.width), dtype=np.uint8)
    yy, xx = np.indices((layout.height, layout.width), dtype=np.float64)
    world_x = layout.world_x_min + (xx + 0.5) / layout.width * (
        layout.world_x_max - layout.world_x_min
    )
    world_y = layout.world_y_min + (yy + 0.5) / layout.height * (
        layout.world_y_max - layout.world_y_min
    )

    for object_id, center_x, dashed in ((1, -4.5, True), (2, 0.0, True), (3, 4.5, True)):
        lane = np.abs(world_x - center_x) <= 0.11
        if dashed:
            lane &= (np.mod(world_y, 2.2) < 1.35) & (world_y < 11.2)
        labels[lane & (labels == 0)] = object_id

    stop = (
        (world_y >= 11.35)
        & (world_y <= 11.78)
        & (np.abs(world_x) <= 8.0)
    )
    labels[stop & (labels == 0)] = 4

    for object_id, center_x in ((5, -4.5), (6, 0.0), (7, 4.5)):
        base_y = 6.35
        body = (
            (np.abs(world_x - center_x) <= 0.24)
            & (world_y >= base_y)
            & (world_y <= base_y + 1.25)
        )
        head_length = 1.15
        head = (
            (world_y >= base_y + 1.25)
            & (world_y <= base_y + 1.25 + head_length)
            & (
                np.abs(world_x - center_x)
                <= 0.72 * (base_y + 1.25 + head_length - world_y) / head_length
            )
        )
        arrow = body | head
        labels[arrow & (labels == 0)] = object_id

    return labels


def _make_albedo(layout: SurfaceLayout, rng: np.random.Generator) -> np.ndarray:
    height, width = layout.height, layout.width
    coarse = rng.normal(0.0, 1.0, (height, width, 1))
    coarse = _box_blur(coarse, max(2, min(width, height) // 24))
    coarse /= max(float(np.std(coarse)), 1e-6)
    medium = rng.normal(0.0, 1.0, (height, width, 1))
    medium = _box_blur(medium, 2)
    medium /= max(float(np.std(medium)), 1e-6)
    fine = rng.normal(0.0, 1.0, (height, width, 1))

    base = np.empty((height, width, 3), dtype=np.float64)
    base[:] = np.array([0.285, 0.292, 0.300])
    base += coarse * np.array([0.045, 0.044, 0.042])
    base += medium * np.array([0.018, 0.019, 0.020])
    base += fine * 0.008
    base = np.clip(base, 0.08, 0.72)

    facility_start = int(round((layout.road_y_max - layout.world_y_min) / (
        layout.world_y_max - layout.world_y_min
    ) * height))
    facility = np.empty((height - facility_start, width, 3), dtype=np.float64)
    facility[:] = np.array([0.455, 0.430, 0.390])
    facility += coarse[facility_start:] * np.array([0.038, 0.034, 0.028])
    facility += medium[facility_start:] * 0.012
    yy_local, xx_local = np.indices(facility.shape[:2], dtype=np.float64)
    seams = (
        (np.abs(np.mod(xx_local, max(width // 8, 8)) - 1.0) <= 1.0)
        | (np.abs(np.mod(yy_local, max((height - facility_start) // 3, 8)) - 1.0) <= 1.0)
    )
    facility[seams] *= 0.72
    base[facility_start:] = facility
    return base


def _make_stains(
    layout: SurfaceLayout,
    marks: np.ndarray,
    rng: np.random.Generator,
    margin_px: int,
) -> tuple[np.ndarray, np.ndarray]:
    safe = marks > 0
    safe = _dilate(safe, margin_px)
    stain = np.zeros((layout.height, layout.width), dtype=np.uint8)
    yy, xx = np.indices((layout.height, layout.width), dtype=np.float64)
    road_end = int(round((layout.road_y_max - layout.world_y_min) / (
        layout.world_y_max - layout.world_y_min
    ) * layout.height))
    candidates = [
        (0.16, 0.12, 10, 17),
        (0.37, 0.21, 14, 25),
        (0.68, 0.16, 9, 15),
        (0.82, 0.33, 12, 22),
        (0.22, 0.47, 10, 18),
        (0.55, 0.43, 15, 27),
        (0.78, 0.58, 9, 16),
        (0.31, 0.72, 12, 19),
        (0.63, 0.76, 14, 24),
        (0.47, 0.88, 8, 14),
    ]
    region_id = 0
    for cx_norm, cy_norm, rmin, rmax in candidates:
        cx = int(cx_norm * (layout.width - 1))
        cy = int(min(cy_norm, 0.94) * (road_end - 1))
        radius_x = int(rng.integers(rmin, rmax + 1))
        radius_y = int(rng.integers(max(rmin // 2, 4), max(rmax // 2, 8) + 1))
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        angle = np.arctan2(yy - cy, xx - cx)
        radius_shape = 1.0 + 0.12 * np.sin(angle * 3.0 + phase)
        ellipse = (
            ((xx - cx) / radius_x) ** 2 + ((yy - cy) / radius_y) ** 2
        ) <= radius_shape**2
        if np.any(ellipse & safe) or np.any(ellipse & (stain > 0)):
            continue
        region_id += 1
        stain[ellipse] = region_id
    desired_regions = min(9, max(3, int(layout.width * layout.height / 12000)))
    attempts = 0
    while region_id < desired_regions and attempts < 600:
        attempts += 1
        cx = int(rng.uniform(0.06, 0.94) * (layout.width - 1))
        cy = int(rng.uniform(0.06, 0.92) * (road_end - 1))
        radius_x = int(
            rng.integers(
                max(3, layout.width // 42),
                max(5, layout.width // 15) + 1,
            )
        )
        radius_y = int(
            rng.integers(
                max(3, radius_x // 2),
                max(5, radius_x) + 1,
            )
        )
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        angle = np.arctan2(yy - cy, xx - cx)
        radius_shape = 1.0 + 0.12 * np.sin(angle * 3.0 + phase)
        ellipse = (
            ((xx - cx) / radius_x) ** 2 + ((yy - cy) / radius_y) ** 2
        ) <= radius_shape**2
        if (
            np.any(ellipse & safe)
            or np.any(ellipse & (stain > 0))
            or (cy + radius_y >= road_end)
            or (cx - radius_x < 0)
            or (cx + radius_x >= layout.width)
        ):
            continue
        region_id += 1
        stain[ellipse] = region_id
    return stain, safe


def _stain_atlas(
    albedo: np.ndarray,
    stain_labels: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    stain_mask = stain_labels > 0
    roughness = rng.normal(0.0, 1.0, albedo.shape[:2])
    roughness = _box_blur(roughness, 2)
    roughness /= max(float(np.std(roughness)), 1e-6)
    edge_soft = _box_blur(stain_mask.astype(np.float64), 1)
    alpha = np.clip(np.where(stain_mask, 0.58, edge_soft * 0.30) + roughness * 0.035, 0.0, 0.82)
    dirt = np.array([0.115, 0.082, 0.052])
    stained = albedo * (1.0 - alpha[..., None]) + dirt * alpha[..., None]
    stained[stain_mask] += rng.normal(0.0, 0.012, (int(stain_mask.sum()), 3))
    return np.clip(stained, 0.0, 1.0), alpha


def _make_specular_base(
    layout: SurfaceLayout, rng: np.random.Generator
) -> np.ndarray:
    low = rng.normal(0.0, 1.0, (layout.height, layout.width))
    low = _box_blur(low, max(3, layout.width // 40))
    low /= max(float(np.std(low)), 1e-6)
    medium = rng.normal(0.0, 1.0, (layout.height, layout.width))
    medium = _box_blur(medium, 3)
    medium /= max(float(np.std(medium)), 1e-6)
    yy, xx = np.indices((layout.height, layout.width), dtype=np.float64)
    film = 0.5 + 0.5 * np.sin(xx / layout.width * 9.0 + yy / layout.height * 4.0)
    field = 0.58 * low + 0.30 * medium + 0.12 * film
    field = (field - field.min()) / max(float(field.max() - field.min()), 1e-6)
    field = np.clip((field - 0.38) / 0.62, 0.0, 1.0) ** 1.7
    road_end = int(round((layout.road_y_max - layout.world_y_min) / (
        layout.world_y_max - layout.world_y_min
    ) * layout.height))
    field[road_end:] *= 0.35
    return field


def _noise_for_view(
    clean: np.ndarray, rng: np.random.Generator, low_light: bool
) -> np.ndarray:
    sigma = 0.019 if low_light else 0.009
    gaussian = rng.normal(0.0, sigma, clean.shape)
    shot = rng.poisson(np.clip(clean, 0.0, 1.0) * 700.0) / 700.0 - clean
    return clean + gaussian + shot * 0.32


def _camera_specular_gain(index: int, count: int) -> float:
    phases = [0.43, 0.34, 0.51, 0.39, 0.27, 0.47, 0.31, 0.44]
    return phases[index % len(phases)] * (0.82 + 0.32 * ((index + 1) / count))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _default_cameras(count: int) -> list[dict[str, Any]]:
    presets = [
        ([-6.2, -2.6, 5.6], [0.0, 7.2, 0.0], 42.0),
        ([6.2, -2.6, 5.6], [0.0, 7.2, 0.0], 42.0),
        ([-7.1, 9.0, 7.3], [0.0, 8.4, 0.0], 48.0),
        ([7.1, 9.0, 7.3], [0.0, 8.4, 0.0], 48.0),
        ([0.0, 8.5, 13.5], [0.4, 9.0, 0.0], 105.0),
        ([0.0, 18.9, 7.2], [0.0, 8.2, 0.0], 46.0),
        ([-8.2, 16.1, 6.0], [0.0, 7.4, 0.0], 92.0),
        ([8.2, 16.1, 6.0], [0.0, 7.4, 0.0], 92.0),
    ]
    if count <= 0:
        raise ValueError("view_count must be positive")
    result = []
    for index in range(count):
        position, target, fov = presets[index % len(presets)]
        if index >= len(presets):
            phase = 2.0 * math.pi * index / count
            position = [
                7.3 * math.cos(phase),
                8.5 + 7.0 * math.sin(phase),
                6.4,
            ]
        result.append(
            {
                "position": position,
                "target": target,
                "fov_degrees": fov,
            }
        )
    return result


def generate_dataset(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    view_count: int = DEFAULT_VIEW_COUNT,
    image_width: int = DEFAULT_IMAGE_SIZE[0],
    image_height: int = DEFAULT_IMAGE_SIZE[1],
    atlas_width: int = DEFAULT_ATLAS_SIZE[0],
    atlas_height: int = DEFAULT_ATLAS_SIZE[1],
) -> dict[str, Any]:
    if seed < 0:
        raise ValueError("seed must be non-negative")
    if view_count < 2 or view_count > 12:
        raise ValueError("view_count must be in [2, 12]")
    if image_width < 96 or image_height < 72:
        raise ValueError("image size is too small")
    if atlas_width < 96 or atlas_height < 96:
        raise ValueError("atlas size is too small")

    output = Path(output_dir)
    layout = SurfaceLayout(
        width=atlas_width,
        height=atlas_height,
        world_x_min=WORLD_X_MIN,
        world_x_max=WORLD_X_MAX,
        world_y_min=WORLD_Y_MIN,
        world_y_max=WORLD_Y_MAX,
        road_y_max=ROAD_WORLD_Y_MAX,
    )
    rng = np.random.default_rng(seed)
    albedo = _make_albedo(layout, rng)
    marks = _draw_markings(layout)
    marking_rgb = np.array([0.900, 0.895, 0.845])
    marking_wear = _box_blur(rng.normal(0.0, 1.0, marks.shape), 2)
    marking_wear /= max(float(np.std(marking_wear)), 1e-6)
    mark_alpha = np.where(marks > 0, np.clip(0.92 + marking_wear * 0.025, 0.78, 1.0), 0.0)
    albedo = albedo * (1.0 - mark_alpha[..., None]) + marking_rgb * mark_alpha[..., None]
    stains, marking_safety = _make_stains(layout, marks, rng, margin_px=3)
    stained_albedo, stain_alpha = _stain_atlas(albedo, stains, rng)
    specular_base = _make_specular_base(layout, rng)

    cameras_meta: list[dict[str, Any]] = []
    files: dict[str, str] = {}
    view_records: list[dict[str, Any]] = []

    with atomic_output(output) as staging:
        for index, preset in enumerate(_default_cameras(view_count)):
            view_id = f"view_{index:03d}"
            view_rng = np.random.default_rng(seed * 1009 + index * 9176 + 37)
            camera = _camera_pose(
                view_id,
                preset["position"],
                preset["target"],
                image_width,
                image_height,
                float(preset["fov_degrees"]),
                f"views/{view_id}_camera.json",
            )
            cameras_meta.append(camera)
            clean, ground_valid = _render_atlas_view(camera, layout, albedo)
            stain_surface = stained_albedo.copy()
            gain = _camera_specular_gain(index, view_count)
            view_specular_base = _make_specular_base(layout, view_rng)
            shifted_base = np.roll(
                specular_base,
                shift=(index * 7 % layout.height, index * 11 % layout.width),
                axis=(0, 1),
            )
            specular_atlas = (
                0.150
                * gain
                * (0.46 * shifted_base + 0.54 * view_specular_base)
                * (0.72 + 0.28 * np.sin(
                    np.indices((layout.height, layout.width))[1] / 13.0
                    + index * 1.7
                ) ** 2)
            )
            specular_atlas = np.clip(specular_atlas, 0.0, 0.54)
            with_spec, _ = _render_atlas_view(camera, layout, stain_surface, specular_atlas)
            observed = _soft_blur_rgb(with_spec, rounds=1)
            observed = _noise_for_view(observed, view_rng, low_light=True)
            observed = np.clip(observed, 0.0, 1.0)
            original_uint8 = np.rint(observed * 255.0).astype(np.uint8)
            spec_truth_atlas = (specular_atlas > 0.075).astype(np.uint8) * 255
            reflection_truth = _mask_atlas_view(camera, layout, spec_truth_atlas)
            stain_view_mask = _mask_atlas_view(camera, layout, stains)
            marking_view_mask = _mask_atlas_view(camera, layout, marks)

            paths = {
                "image": f"views/{view_id}.png",
                "camera": f"views/{view_id}_camera.json",
                "marking_mask": f"views/{view_id}_marking_mask.png",
                "stain_mask": f"views/{view_id}_stain_mask.png",
                "clean_reference": f"references/{view_id}_clean.png",
                "reflection_truth": f"truth/{view_id}_reflection.png",
                "ground_valid": f"truth/{view_id}_ground_valid.png",
            }
            files[f"view:{view_id}:image"] = paths["image"]
            save_png(staging / paths["image"], original_uint8)
            save_png(staging / paths["marking_mask"], marking_view_mask.astype(np.uint8))
            save_png(staging / paths["stain_mask"], stain_view_mask.astype(np.uint8))
            save_png(staging / paths["clean_reference"], np.rint(clean * 255.0))
            save_png(staging / paths["reflection_truth"], reflection_truth)
            save_png(staging / paths["ground_valid"], ground_valid.astype(np.uint8) * 255)
            write_json(staging / paths["camera"], camera)
            view_records.append(
                {
                    "view_id": view_id,
                    "camera_file": paths["camera"],
                    "image_file": paths["image"],
                    "marking_mask_file": paths["marking_mask"],
                    "stain_mask_file": paths["stain_mask"],
                    "clean_reference_file": paths["clean_reference"],
                    "reflection_truth_file": paths["reflection_truth"],
                    "ground_valid_file": paths["ground_valid"],
                    "image_size": [image_width, image_height],
                    "specular_gain": gain,
                }
            )

        clean_atlas_u8 = np.rint(np.clip(albedo, 0.0, 1.0) * 255.0).astype(np.uint8)
        stained_atlas_u8 = np.rint(np.clip(stained_albedo, 0.0, 1.0) * 255.0).astype(np.uint8)
        facility_start = int(round((layout.road_y_max - layout.world_y_min) / (
            layout.world_y_max - layout.world_y_min
        ) * layout.height))
        surface_paths = {
            "surface_texture_reference": "surface/surface_texture_reference.png",
            "facility_texture_reference": "surface/facility_texture_reference.png",
            "marking_labels_reference": "surface/marking_labels_reference.png",
            "stain_labels_reference": "surface/stain_labels_reference.png",
            "stained_reference": "surface/stained_surface.png",
            "specular_base_reference": "surface/specular_base_reference.png",
            "stain_alpha_reference": "surface/stain_alpha_reference.png",
        }
        save_png(staging / surface_paths["surface_texture_reference"], clean_atlas_u8)
        save_png(staging / surface_paths["facility_texture_reference"], clean_atlas_u8[facility_start:])
        save_png(staging / surface_paths["marking_labels_reference"], marks)
        save_png(staging / surface_paths["stain_labels_reference"], stains)
        save_png(staging / surface_paths["stained_reference"], stained_atlas_u8)
        save_png(
            staging / surface_paths["specular_base_reference"],
            np.rint(specular_base * 255.0),
        )
        save_png(
            staging / surface_paths["stain_alpha_reference"],
            np.rint(stain_alpha * 255.0),
        )
        save_npy(staging / "surface/surface_texture_reference.npy", clean_atlas_u8)
        save_npy(staging / "truth/marking_labels.npy", marks)
        save_npy(staging / "truth/stain_labels.npy", stains)
        save_npy(staging / "truth/stain_alpha.npy", stain_alpha.astype(np.float32))

        manifest = {
            "schema_version": SCHEMA_VERSION,
            "dataset_id": f"roadtex_seed_{seed}",
            "generator_seed": seed,
            "generated_by": "roadtex.generator",
            "view_count": view_count,
            "image_size": [image_width, image_height],
            "surface_layout": {
                "atlas_width": layout.width,
                "atlas_height": layout.height,
                "world_bounds": [
                    [layout.world_x_min, layout.world_y_min, 0.0],
                    [layout.world_x_max, layout.world_y_max, 0.0],
                ],
                "road_world_y_max": layout.road_y_max,
                "plane_normal": [0.0, 0.0, 1.0],
                "charts": [
                    {
                        "id": "road_surface",
                        "atlas_bounds": [0, 0, layout.width, facility_start],
                        "world_bounds": [
                            [layout.world_x_min, layout.world_y_min, 0.0],
                            [layout.world_x_max, layout.road_y_max, 0.0],
                        ],
                    },
                    {
                        "id": "facility_surface",
                        "atlas_bounds": [0, facility_start, layout.width, layout.height],
                        "world_bounds": [
                            [layout.world_x_min, layout.road_y_max, 0.0],
                            [layout.world_x_max, layout.world_y_max, 0.0],
                        ],
                    },
                ],
            },
            "markings": [
                {"object_id": object_id, "name": name}
                for object_id, name in sorted(MARKING_NAMES.items())
            ],
            "stain_regions": [
                {
                    "region_id": int(region_id),
                    "pixel_count": int(np.sum(stains == region_id)),
                }
                for region_id in np.unique(stains[stains > 0])
            ],
            "surface_files": surface_paths,
            "views": view_records,
            "thresholds": {
                "stain_marking_min_margin_px": 3,
                "specular_truth_threshold": 0.075,
            },
            "determinism": {
                "rng": "numpy.PCG64",
                "png_compress_level": 3,
                "json_sort_keys": True,
            },
        }
        write_json(staging / "manifest.json", manifest)
        write_json(
            staging / "cameras.json",
            {
                "schema_version": SCHEMA_VERSION,
                "cameras": cameras_meta,
            },
        )

        fingerprint: dict[str, str] = {}
        for path in sorted(staging.rglob("*")):
            if path.is_file() and not path.name.endswith(".npy"):
                fingerprint[str(path.relative_to(staging))] = _sha256(path)
        manifest["fingerprints"] = fingerprint
        write_json(staging / "manifest.json", manifest)
    return manifest
