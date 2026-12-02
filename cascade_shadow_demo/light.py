"""Directional light-space orthographic fit for each cascade."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .cascade import CascadeRow, SplitPlan
from .config import LightConfig, RenderConfig
from .math3d import Basis, frustum_slice_corners, look_at, normalize, square_ortho_bounds


@dataclass
class LightCascade:
    cascade_id: int
    basis: Basis
    left: float
    right: float
    bottom: float
    top: float
    side: float
    resolution: int
    depth_map: np.ndarray | None = None
    raster_fingerprint: str | None = None

    @property
    def texel_world(self) -> float:
        return self.side / max(1, self.resolution)

    def bounds_tuple(self) -> tuple[float, float, float, float]:
        return self.left, self.right, self.bottom, self.top


def build_light_cascade(
    plan: SplitPlan,
    row: CascadeRow,
    camera_basis: Basis,
    render_config: RenderConfig,
    light_config: LightConfig,
    resolution: int,
) -> LightCascade:
    aspect = render_config.width / max(1, render_config.height)
    corners = frustum_slice_corners(
        camera_basis,
        row.near_depth,
        row.far_depth,
        render_config.fov_y_deg,
        aspect,
    )
    ray_direction = normalize(light_config.direction)
    light_center = corners.mean(axis=0)
    light_eye = light_center - ray_direction * float(light_config.light_distance)
    basis = look_at(light_eye, light_center, label=f"light-cascade-{row.cascade_id}")
    corner_coords = basis.coordinates(corners)
    left, right, bottom, top, side = square_ortho_bounds(
        corner_coords[:, 0], corner_coords[:, 1], margin=float(light_config.fit_margin)
    )
    return LightCascade(
        cascade_id=row.cascade_id,
        basis=basis,
        left=left,
        right=right,
        bottom=bottom,
        top=top,
        side=side,
        resolution=int(resolution),
    )


def build_all_light_cascades(
    plan: SplitPlan,
    camera_basis: Basis,
    render_config: RenderConfig,
    light_config: LightConfig,
    resolutions: list[int],
) -> list[LightCascade]:
    return [
        build_light_cascade(plan, row, camera_basis, render_config, light_config, resolutions[row.cascade_id])
        for row in plan.rows
    ]
