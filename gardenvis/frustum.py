"""六视锥平面的批量球面判交。

对每个包围球计算球心到六个归一化平面的有符号距离 ``d_i``：

- 完全在外 ``outside``：存在平面使 ``d_i + r < -eps``（整个球位于平面外侧）；
- 完全在内 ``inside``：所有平面满足 ``d_i - r >= -eps``（球完全位于锥内）；
- 跨越边界 ``crossing``：其余情况（球与某平面相交，含球心恰在平面上）。

跨越者与完全在内者共同构成粗剔除候选；跨越者一律保留，避免近景大树冠被整棵误删。
"""
from __future__ import annotations

import numpy as np

from . import FRUST_CROSSING, FRUST_INSIDE, FRUST_OUTSIDE
from .camera import PLANE_NAMES, frustum_planes
from .model import CameraView, FrustumResult


def signed_distances(planes: np.ndarray, centers: np.ndarray) -> np.ndarray:
    """``(N,6)`` 球心到各平面的有符号距离（平面已归一化）。"""
    return centers @ planes[:, :3].T + planes[:, 3][None, :]


def classify_spheres(
    cam: CameraView,
    centers: np.ndarray,
    radii: np.ndarray,
    eps: float = 1e-8,
    planes: np.ndarray | None = None,
) -> FrustumResult:
    """批量球面-视锥分类。

    退化处理：
    - 球心恰在平面上（``d_i≈0``）且 ``r>0`` 时，``d_i-r<0`` 且 ``d_i+r>0``，
      自然落入 crossing；
    - 近裁剪面极近、球跨越近平面时同样判为 crossing 并保留候选；
    - ``r=0`` 的点实例按点-平面规则分类（恰在平面上视为 crossing 之外？
      点在平面上属于锥边界，按保守原则记 crossing 保留）。
    """
    centers = np.asarray(centers, dtype=np.float64)
    radii = np.asarray(radii, dtype=np.float64)
    if planes is None:
        planes = frustum_planes(cam)
    dist = signed_distances(planes, centers)  # (N,6)

    radius = radii[:, None]
    # 球在某平面外侧的最远距离量：d + r；< -eps 表示整球在该平面外
    outside_hit = np.any(dist + radius < -eps, axis=1)
    # 整球在所有平面内侧：d - r >= -eps
    inside_all = np.all(dist - radius >= -eps, axis=1)

    labels = np.full(centers.shape[0], FRUST_CROSSING, dtype=np.int8)
    labels[inside_all & ~outside_hit] = FRUST_INSIDE
    labels[outside_hit] = FRUST_OUTSIDE
    # 半径为 0 且球心恰好落在某平面上：上面 inside_all 成立（d-0>= -eps）会被判 inside，
    # 但边界点按保守策略应保留；若任意 |d|<=eps 则改判 crossing。
    zero_radius_boundary = (radii <= 0.0) & np.any(np.abs(dist) <= eps, axis=1)
    labels[zero_radius_boundary] = FRUST_CROSSING

    return FrustumResult(labels=labels, signed_distances=dist, plane_names=list(PLANE_NAMES))


def sphere_fully_outside(planes: np.ndarray, center: np.ndarray, radius: float,
                         eps: float = 1e-8) -> bool:
    """单个包围球是否完全位于视锥之外（供增量影响判定使用，保守且精确）。"""
    center = np.asarray(center, dtype=np.float64)
    dist = planes[:, :3] @ center + planes[:, 3]  # 六个平面的有符号距离
    return bool(np.any(dist + float(radius) < -eps))


def frustum_candidate_mask(result: FrustumResult) -> np.ndarray:
    return result.labels != FRUST_OUTSIDE
