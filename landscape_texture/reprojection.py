from __future__ import annotations

from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .cameras import atlas_to_camera_homography, project_world_points

BACKGROUND_RGB = np.array([224, 233, 238], dtype=np.uint8)


def sample_bilinear(image: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    array = np.asarray(image)
    x_array = np.asarray(x, dtype=np.float64)
    y_array = np.asarray(y, dtype=np.float64)
    original_shape = x_array.shape
    flat_x = x_array.ravel()
    flat_y = y_array.ravel()
    height, width = array.shape[:2]

    index_x = flat_x - 0.5
    index_y = flat_y - 0.5
    x0 = np.floor(index_x).astype(np.int64)
    y0 = np.floor(index_y).astype(np.int64)
    fraction_x = (index_x - x0).astype(np.float64)
    fraction_y = (index_y - y0).astype(np.float64)

    x0_clipped = np.clip(x0, 0, width - 1)
    x1_clipped = np.clip(x0 + 1, 0, width - 1)
    y0_clipped = np.clip(y0, 0, height - 1)
    y1_clipped = np.clip(y0 + 1, 0, height - 1)

    if array.ndim == 3:
        color_channels = array.shape[2]
        top_left = array[y0_clipped, x0_clipped].astype(np.float64)
        top_right = array[y0_clipped, x1_clipped].astype(np.float64)
        bottom_left = array[y1_clipped, x0_clipped].astype(np.float64)
        bottom_right = array[y1_clipped, x1_clipped].astype(np.float64)
        fx = fraction_x[:, None]
        fy = fraction_y[:, None]
        values = (
            top_left * (1.0 - fx) * (1.0 - fy)
            + top_right * fx * (1.0 - fy)
            + bottom_left * (1.0 - fx) * fy
            + bottom_right * fx * fy
        )
        return values.reshape(original_shape + (color_channels,))

    top_left = array[y0_clipped, x0_clipped].astype(np.float64)
    top_right = array[y0_clipped, x1_clipped].astype(np.float64)
    bottom_left = array[y1_clipped, x0_clipped].astype(np.float64)
    bottom_right = array[y1_clipped, x1_clipped].astype(np.float64)
    values = (
        top_left * (1.0 - fraction_x) * (1.0 - fraction_y)
        + top_right * fraction_x * (1.0 - fraction_y)
        + bottom_left * (1.0 - fraction_x) * fraction_y
        + bottom_right * fraction_x * fraction_y
    )
    return values.reshape(original_shape)


def render_texture_view(
    sample: dict[str, Any],
    atlas_rgb: np.ndarray,
    density_atlas: np.ndarray,
    camera: dict[str, Any],
    chunk_rows: int = 64,
) -> dict[str, np.ndarray]:
    atlas_height, atlas_width = atlas_rgb.shape[:2]
    camera_height = int(camera["height"])
    camera_width = int(camera["width"])
    homography = atlas_to_camera_homography(camera, sample["terrain"]["extent"], (atlas_height, atlas_width))
    inverse_homography = np.linalg.inv(homography)

    rgb_out = np.full((camera_height, camera_width, 3), BACKGROUND_RGB, dtype=np.uint8)
    density_out = np.zeros((camera_height, camera_width), dtype=np.float32)
    valid_out = np.zeros((camera_height, camera_width), dtype=bool)

    for row_start in range(0, camera_height, chunk_rows):
        row_end = min(camera_height, row_start + chunk_rows)
        rows = np.arange(row_start, row_end)[:, None]
        cols = np.arange(camera_width)[None, :]
        camera_x = cols + 0.5
        camera_y = rows + 0.5
        homogeneous = np.stack(
            [
                np.broadcast_to(camera_x, (row_end - row_start, camera_width)),
                np.broadcast_to(camera_y, (row_end - row_start, camera_width)),
                np.ones((row_end - row_start, camera_width), dtype=np.float64),
            ],
            axis=0,
        )
        mapped = np.einsum("ij,jhw->ihw", inverse_homography, homogeneous)
        scale = mapped[2]
        atlas_x = mapped[0] / scale
        atlas_y = mapped[1] / scale
        valid = (atlas_x >= 0.0) & (atlas_x <= atlas_width) & (atlas_y >= 0.0) & (atlas_y <= atlas_height)

        sampled_rgb = sample_bilinear(atlas_rgb, atlas_x, atlas_y)
        sampled_rgb_u8 = np.clip(np.rint(sampled_rgb), 0, 255).astype(np.uint8)
        sampled_density = sample_bilinear(density_atlas.astype(np.float32), atlas_x, atlas_y).astype(np.float32)

        rgb_chunk = rgb_out[row_start:row_end]
        density_chunk = density_out[row_start:row_end]
        valid_chunk = valid_out[row_start:row_end]
        rgb_chunk[valid] = sampled_rgb_u8[valid]
        density_chunk[valid] = sampled_density[valid]
        valid_chunk[valid] = True

    return {
        "rgb": rgb_out,
        "density": density_out,
        "valid_mask": valid_out,
        "homography": homography,
    }


def render_occluders(
    rgb_image: np.ndarray,
    camera: dict[str, Any],
    occluders: list[dict[str, Any]],
) -> tuple[np.ndarray, np.ndarray]:
    image = Image.fromarray(rgb_image, mode="RGB")
    mask_image = Image.new("L", image.size, color=0)
    draw = ImageDraw.Draw(image)
    mask_draw = ImageDraw.Draw(mask_image)

    face_records: list[dict[str, Any]] = []
    for occluder in occluders:
        center = np.asarray(occluder.get("center", [0.0, 0.0, 0.0]), dtype=np.float64)
        size = np.asarray(occluder.get("size", occluder.get("dimensions", [1.0, 1.0, 1.0])), dtype=np.float64)
        if size.shape != (3,) or np.any(size <= 0):
            continue
        half = size / 2.0
        corners = np.array(
            [
                [center[0] + sx * half[0], center[1] + sy * half[1], center[2] + sz * half[2]]
                for sx in (-1, 1)
                for sy in (-1, 1)
                for sz in (-1, 1)
            ],
            dtype=np.float64,
        )
        image_points, depths = project_world_points(camera, corners)
        face_indices = [
            [0, 1, 3, 2],
            [4, 6, 7, 5],
            [0, 4, 5, 1],
            [2, 3, 7, 6],
            [0, 2, 6, 4],
            [1, 5, 7, 3],
        ]
        for face_index, indices in enumerate(face_indices):
            face_depth = float(np.mean(depths[indices]))
            if np.any(depths[indices] <= 0):
                continue
            face_records.append(
                {
                    "depth": face_depth,
                    "points": image_points[indices],
                    "color": occluder.get("color", [150, 140, 122]),
                    "occluder_id": str(occluder.get("id", "occluder")),
                    "face_index": face_index,
                }
            )

    for record in sorted(face_records, key=lambda item: item["depth"], reverse=True):
        points = [(float(point[0]), float(point[1])) for point in record["points"]]
        color = record["color"]
        fill = tuple(int(np.clip(channel, 0, 255)) for channel in color) if isinstance(color, (list, tuple, np.ndarray)) else (150, 140, 122)
        draw.polygon(points, fill=fill, outline=(58, 52, 46))
        mask_draw.polygon(points, fill=255)

    return np.asarray(image, dtype=np.uint8), np.asarray(mask_image, dtype=bool)


def render_all_views(
    sample: dict[str, Any],
    atlas_rgb: np.ndarray,
    density_atlas: np.ndarray,
) -> dict[str, dict[str, Any]]:
    views: dict[str, dict[str, Any]] = {}
    for camera in sample["cameras"]:
        rendered = render_texture_view(sample, atlas_rgb, density_atlas, camera)
        composite = rendered["rgb"].copy()
        occlusion_mask = np.zeros(composite.shape[:2], dtype=bool)
        if sample.get("occluders"):
            composite, occlusion_mask = render_occluders(composite, camera, sample["occluders"])
        views[str(camera["id"])] = {
            "camera": camera,
            "rgb_texture": rendered["rgb"],
            "density": rendered["density"],
            "valid_mask": rendered["valid_mask"],
            "homography": rendered["homography"],
            "composite_rgb": composite,
            "occlusion_mask": occlusion_mask,
        }
    return views
