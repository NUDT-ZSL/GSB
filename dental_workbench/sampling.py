from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .model import MeshParameters, SurfacePatch


@dataclass(frozen=True)
class PointMetric:
    k_min: float
    k_max: float
    k_abs_max: float
    direction_max: tuple[float, float, float]
    curvature_level: int
    clearance: float
    gap_level: int
    target_level: int
    triggers: tuple[str, ...]


def physical_span(patch: SurfacePatch) -> float:
    controls = patch.control_points.reshape(-1, 3)
    return float(np.max(np.ptp(controls, axis=0)))


def curvature_subdivision_level(
    max_abs_curvature: float, span: float, parameters: MeshParameters
) -> int:
    """Map curvature to a subdivision level with monotone density behavior."""
    if not np.isfinite(max_abs_curvature) or max_abs_curvature <= 0.0:
        return parameters.min_level
    # A factor of two is deliberately conservative: real B-spline triangles
    # span regions where curvature varies, whereas the local sagitta formula
    # assumes constant curvature.
    target_cell = math.sqrt(2.0 * parameters.max_chord_error / max_abs_curvature)
    density = 1.0 / target_cell
    density = min(density, parameters.curvature_density_cap)
    if density * span <= 1.0:
        level = 0
    else:
        level = int(math.ceil(math.log2(density * span)))
    return int(min(parameters.max_level, max(parameters.min_level, level)))


def contact_subdivision_level(
    clearance: float, span: float, parameters: MeshParameters
) -> int:
    if clearance > parameters.contact_gap_threshold:
        return parameters.min_level
    # Aim for the triangle edges, not just the quadtree cell edge, to be below
    # the requested contact-region limit.
    target = parameters.contact_cell_size_limit * 0.42
    count = max(span / max(target, 1.0e-12), 1.0)
    level = int(math.ceil(math.log2(count)))
    return int(min(parameters.max_level, max(parameters.min_level, level)))


def evaluate_point_metric(
    patch: SurfacePatch,
    u: float,
    v: float,
    parameters: MeshParameters,
    clearance_fn: Callable[[SurfacePatch, np.ndarray], float],
    span: float | None = None,
) -> PointMetric:
    k1, k2, k_min, k_max, dir_max, _ = patch.curvature(float(u), float(v))
    point = patch.evaluate(float(u), float(v))
    clearance = float(clearance_fn(patch, point))
    if span is None:
        span = physical_span(patch)
    curvature_level = curvature_subdivision_level(abs(k_max), span, parameters)
    gap_level = contact_subdivision_level(clearance, span, parameters)
    triggers: list[str] = []
    if curvature_level > parameters.min_level:
        triggers.append("curvature")
    if clearance <= parameters.contact_gap_threshold:
        triggers.append("gap")
    return PointMetric(
        k_min=float(k_min),
        k_max=float(k_max),
        k_abs_max=float(abs(k_max)),
        direction_max=tuple(float(x) for x in dir_max),
        curvature_level=curvature_level,
        clearance=clearance,
        gap_level=gap_level,
        target_level=max(curvature_level, gap_level),
        triggers=tuple(triggers),
    )
