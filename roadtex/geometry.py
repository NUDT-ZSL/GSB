"""Camera validation, surface atlas mapping and multi-view sampling."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    ROAD_WORLD_Y_MAX,
    WORLD_X_MAX,
    WORLD_X_MIN,
    WORLD_Y_MAX,
    WORLD_Y_MIN,
)
from .errors import fail


def _finite_array(
    value: Any,
    shape: tuple[int, ...],
    path: str,
    code: str,
    field: str,
) -> np.ndarray:
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError):
        fail(code, f"{field} must be numeric with shape {shape}", files=[path], field=field)
    if array.shape != shape:
        fail(
            code,
            f"{field} must have shape {shape}, got {array.shape}",
            files=[path],
            field=field,
        )
    if not np.all(np.isfinite(array)):
        fail("E_CAMERA_VALUE", f"{field} contains non-finite values", files=[path], field=field)
    return array


@dataclass
class Camera:
    view_id: str
    width: int
    height: int
    intrinsics: np.ndarray
    extrinsics: np.ndarray
    position: np.ndarray
    rotation_cw: np.ndarray
    source_file: str

    @classmethod
    def from_dict(cls, raw: dict[str, Any], path: Path) -> "Camera":
        try:
            view_id = str(raw["view_id"])
            width = int(raw["width"])
            height = int(raw["height"])
        except (KeyError, TypeError, ValueError) as exc:
            fail("E_SCHEMA", f"Camera metadata is incomplete: {exc}", files=[str(path)])
        if width <= 0 or height <= 0:
            fail("E_IMAGE_SIZE", "Camera width/height must be positive", files=[str(path)])
        intrinsics = _finite_array(
            raw.get("intrinsics"), (3, 3), str(path), "E_CAMERA_INTRINSICS_SHAPE", "intrinsics"
        )
        extrinsics = _finite_array(
            raw.get("extrinsics"), (4, 4), str(path), "E_CAMERA_EXTRINSICS_SHAPE", "extrinsics"
        )
        if not np.allclose(extrinsics[3], [0, 0, 0, 1], atol=1e-9):
            fail("E_CAMERA_VALUE", "Extrinsics bottom row must be [0,0,0,1]", files=[str(path)])
        if abs(intrinsics[2, 2]) < 1e-12:
            fail("E_CAMERA_VALUE", "Intrinsic homogeneous scale is degenerate", files=[str(path)])
        rotation_wc = extrinsics[:3, :3]
        translation_wc = extrinsics[:3, 3]
        det = float(np.linalg.det(rotation_wc))
        if abs(det - 1.0) > 1e-4:
            fail(
                "E_CAMERA_VALUE",
                "Extrinsic rotation determinant must be close to 1",
                files=[str(path)],
                details={"determinant": det},
            )
        if abs(float(intrinsics[0, 0])) < 1e-9 or abs(float(intrinsics[1, 1])) < 1e-9:
            fail("E_CAMERA_VALUE", "Camera focal lengths must be non-zero", files=[str(path)])
        rotation_cw = rotation_wc.T
        position = -rotation_cw @ translation_wc
        return cls(
            view_id=view_id,
            width=width,
            height=height,
            intrinsics=intrinsics,
            extrinsics=extrinsics,
            position=position,
            rotation_cw=rotation_cw,
            source_file=str(path),
        )

    def project(self, world: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        points = np.asarray(world, dtype=np.float64)
        flat = points.reshape(-1, 3)
        camera_points = flat @ self.extrinsics[:3, :3].T + self.extrinsics[:3, 3]
        z = camera_points[:, 2]
        valid = z > 1e-7
        safe_z = np.where(valid, z, 1.0)
        u = (
            self.intrinsics[0, 0] * camera_points[:, 0]
            + self.intrinsics[0, 1] * camera_points[:, 1]
            + self.intrinsics[0, 2] * camera_points[:, 2]
        ) / safe_z
        v = (
            self.intrinsics[1, 0] * camera_points[:, 0]
            + self.intrinsics[1, 1] * camera_points[:, 1]
            + self.intrinsics[1, 2] * camera_points[:, 2]
        ) / safe_z
        valid &= (u >= 0.0) & (v >= 0.0) & (u <= self.width - 1) & (v <= self.height - 1)
        return (
            u.reshape(points.shape[:-1]),
            v.reshape(points.shape[:-1]),
            valid.reshape(points.shape[:-1]),
        )

    def pixel_directions(self, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        x = (
            (np.asarray(u, dtype=np.float64) - self.intrinsics[0, 2])
            / self.intrinsics[0, 0]
        )
        y = (
            (np.asarray(v, dtype=np.float64) - self.intrinsics[1, 2])
            / self.intrinsics[1, 1]
        )
        directions = np.stack([x, y, np.ones_like(x)], axis=-1)
        return directions @ self.rotation_cw.T

    def ray_ground_intersection(
        self, u: np.ndarray, v: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        directions = self.pixel_directions(u, v)
        dz = directions[..., 2]
        valid = np.abs(dz) > 1e-9
        t = np.where(valid, -self.position[2] / np.where(valid, dz, 1.0), np.inf)
        valid &= t > 0.0
        world = self.position + directions * t[..., None]
        return world, valid


@dataclass(frozen=True)
class SurfaceLayout:
    width: int
    height: int
    world_x_min: float = WORLD_X_MIN
    world_x_max: float = WORLD_X_MAX
    world_y_min: float = WORLD_Y_MIN
    world_y_max: float = WORLD_Y_MAX
    road_y_max: float = ROAD_WORLD_Y_MAX

    @classmethod
    def from_manifest(cls, manifest: dict[str, Any], path: Path) -> "SurfaceLayout":
        raw = manifest.get("surface_layout")
        if not isinstance(raw, dict):
            fail("E_SCHEMA", "Dataset manifest lacks surface_layout", files=[str(path)])
        try:
            width = int(raw["atlas_width"])
            height = int(raw["atlas_height"])
            world = raw["world_bounds"]
            xmin, ymin = float(world[0][0]), float(world[0][1])
            xmax, ymax = float(world[1][0]), float(world[1][1])
            road_ymax = float(raw.get("road_world_y_max", (ymin + ymax) * 0.75))
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            fail("E_SCHEMA", f"Invalid surface layout: {exc}", files=[str(path)])
        if width < 2 or height < 2 or xmax <= xmin or ymax <= ymin:
            fail("E_SCHEMA", "Surface atlas dimensions/world bounds are invalid", files=[str(path)])
        if not (ymin < road_ymax < ymax):
            fail("E_SCHEMA", "road_world_y_max must lie inside world y bounds", files=[str(path)])
        return cls(width, height, xmin, xmax, ymin, ymax, road_ymax)

    @property
    def meters_per_pixel_x(self) -> float:
        return (self.world_x_max - self.world_x_min) / self.width

    @property
    def meters_per_pixel_y(self) -> float:
        return (self.world_y_max - self.world_y_min) / self.height

    def atlas_pixel_centers(self) -> tuple[np.ndarray, np.ndarray]:
        yy, xx = np.indices((self.height, self.width), dtype=np.float64)
        px = xx + 0.5
        py = yy + 0.5
        return px, py

    def atlas_to_world(self) -> np.ndarray:
        px, py = self.atlas_pixel_centers()
        x = self.world_x_min + px / self.width * (self.world_x_max - self.world_x_min)
        y = self.world_y_min + py / self.height * (self.world_y_max - self.world_y_min)
        z = np.zeros_like(x)
        return np.stack([x, y, z], axis=-1)

    def world_to_atlas(self, world: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        points = np.asarray(world, dtype=np.float64)
        x = (points[..., 0] - self.world_x_min) / (
            self.world_x_max - self.world_x_min
        ) * self.width - 0.5
        y = (points[..., 1] - self.world_y_min) / (
            self.world_y_max - self.world_y_min
        ) * self.height - 0.5
        return x, y

    def inside_world(self, world: np.ndarray) -> np.ndarray:
        points = np.asarray(world)
        return (
            (points[..., 0] >= self.world_x_min)
            & (points[..., 0] <= self.world_x_max)
            & (points[..., 1] >= self.world_y_min)
            & (points[..., 1] <= self.world_y_max)
        )

    def chart_for_y(self, atlas_y: int) -> str:
        y_world = self.world_y_min + (atlas_y + 0.5) / self.height * (
            self.world_y_max - self.world_y_min
        )
        return "road_surface" if y_world < self.road_y_max else "facility_surface"


def sample_bilinear(
    image: np.ndarray, x: np.ndarray, y: np.ndarray, valid: np.ndarray
) -> np.ndarray:
    height, width = image.shape[:2]
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = x0 + 1
    y1 = y0 + 1
    inside = valid & (x0 >= 0) & (y0 >= 0) & (x1 < width) & (y1 < height)
    sx = x - x0
    sy = y - y0
    sx[~inside] = 0.0
    sy[~inside] = 0.0
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y1, 0, height - 1)
    source = image.astype(np.float64)
    if source.ndim == 2:
        source = source[..., None]
    top = source[y0c, x0c] * (1.0 - sx)[..., None] + source[y0c, x1c] * sx[..., None]
    bottom = source[y1c, x0c] * (1.0 - sx)[..., None] + source[y1c, x1c] * sx[..., None]
    result = top * (1.0 - sy)[..., None] + bottom * sy[..., None]
    result[~inside] = 0.0
    if image.ndim == 2:
        result = result[..., 0]
    return result


def sample_nearest(
    image: np.ndarray, x: np.ndarray, y: np.ndarray, valid: np.ndarray
) -> np.ndarray:
    height, width = image.shape[:2]
    xi = np.rint(x).astype(np.int64)
    yi = np.rint(y).astype(np.int64)
    inside = valid & (xi >= 0) & (yi >= 0) & (xi < width) & (yi < height)
    result = np.zeros(x.shape, dtype=image.dtype)
    result[inside] = image[yi[inside], xi[inside]]
    return result


def surface_observations(
    layout: SurfaceLayout,
    cameras: list[Camera],
    images: list[np.ndarray],
    *,
    nearest: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[dict[str, Any]]]:
    """Sample every view into the common atlas and measure sample residuals."""

    world = layout.atlas_to_world()
    observations = np.zeros(
        (len(cameras), layout.height, layout.width, 3), dtype=np.float64
    )
    valid_maps = np.zeros((len(cameras), layout.height, layout.width), dtype=bool)
    residual_maps = np.zeros(
        (len(cameras), layout.height, layout.width), dtype=np.float64
    )
    summaries: list[dict[str, Any]] = []

    for index, (camera, image) in enumerate(zip(cameras, images, strict=True)):
        if image.shape[:2] != (camera.height, camera.width):
            fail(
                "E_IMAGE_SIZE",
                "Image size does not match camera metadata",
                files=[str(camera.source_file)],
                details={
                    "camera_size": [camera.width, camera.height],
                    "image_size": [image.shape[1], image.shape[0]],
                },
            )
        u, v, valid = camera.project(world)
        # Residual is the sub-pixel resampling distance in the original camera.
        world_back, ground_valid = camera.ray_ground_intersection(np.rint(u), np.rint(v))
        residual = np.sqrt((u - np.rint(u)) ** 2 + (v - np.rint(v)) ** 2)
        valid &= ground_valid
        residual[~valid] = np.inf
        if nearest:
            sampled = sample_nearest(image, u, v, valid)
        else:
            sampled = sample_bilinear(image, u, v, valid)
        observations[index] = np.where(valid[..., None], sampled, 0.0)
        valid_maps[index] = valid
        residual_maps[index] = np.where(valid, residual, 0.0)
        covered = int(valid.sum())
        residual_values = residual[valid]
        summaries.append(
            {
                "view_id": camera.view_id,
                "covered_surface_pixels": covered,
                "coverage_ratio": covered / float(layout.width * layout.height),
                "mean_reprojection_residual_px": (
                    float(np.mean(residual_values)) if residual_values.size else math.inf
                ),
                "p95_reprojection_residual_px": (
                    float(np.percentile(residual_values, 95))
                    if residual_values.size
                    else math.inf
                ),
                "max_reprojection_residual_px": (
                    float(np.max(residual_values)) if residual_values.size else math.inf
                ),
            }
        )
    return observations, valid_maps, residual_maps, summaries
