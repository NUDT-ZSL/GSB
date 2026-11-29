"""Reference comparison, geometry-derived regions, and heatmap rendering."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import E_REFERENCE_INVALID, E_REFERENCE_MISSING, fail
from .geometry import GBuffer
from .scene import Scene

LUMA_WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float64)
REGION_NAMES = ("furniture_edge", "wall_corner", "open_area")


@dataclass
class ViewAnalysis:
    view_id: str
    error_signed: np.ndarray
    error_absolute: np.ndarray
    heatmap_rgb: np.ndarray
    masks: dict[str, np.ndarray]
    metrics: dict


def load_reference(path: Path, height: int, width: int) -> np.ndarray:
    if path is None or not path.exists():
        fail(
            E_REFERENCE_MISSING,
            "$.cameras[].reference",
            f"Reference path-traced image is missing: {path}",
        )
    try:
        reference = np.load(path, allow_pickle=False)
    except (OSError, ValueError) as exc:
        fail(E_REFERENCE_INVALID, "$.cameras[].reference", f"Cannot read reference: {exc}")
    reference = np.asarray(reference)
    if reference.ndim == 2:
        reference = np.repeat(reference[:, :, None], 3, axis=2)
    if reference.ndim != 3 or reference.shape[2] not in (3, 4):
        fail(
            E_REFERENCE_INVALID,
            "$.cameras[].reference",
            f"Reference must have shape [H, W, 3], got {reference.shape}",
        )
    if reference.shape[:2] != (height, width):
        fail(
            E_REFERENCE_INVALID,
            "$.cameras[].reference",
            f"Reference resolution {reference.shape[:2]} does not match {(height, width)}",
        )
    reference = reference[:, :, :3]
    if reference.dtype == np.uint8:
        reference = reference.astype(np.float64) / 255.0
    else:
        reference = reference.astype(np.float64)
        if reference.size and float(np.nanmax(reference)) > 1.5:
            reference /= 255.0
    if not np.all(np.isfinite(reference)):
        fail(E_REFERENCE_INVALID, "$.cameras[].reference", "Reference contains NaN/Inf")
    return np.clip(reference, 0.0, 1.0)


def luma(image: np.ndarray) -> np.ndarray:
    return np.einsum("...c,c->...", image, LUMA_WEIGHTS)


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    result = mask.copy()
    height, width = mask.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx == 0 and dy == 0:
                continue
            shifted = np.zeros_like(mask)
            y0 = max(0, dy)
            y1 = min(height, height + dy)
            x0 = max(0, dx)
            x1 = min(width, width + dx)
            if y1 <= y0 or x1 <= x0:
                continue
            shifted[y0:y1, x0:x1] = mask[
                max(0, -dy) : min(height, height - dy),
                max(0, -dx) : min(width, width - dx),
            ]
            result |= shifted
    return result


def geometry_regions(
    scene: Scene,
    gbuffer: GBuffer,
    neighbor_radius: int = 2,
    depth_tolerance: float = 0.04,
    normal_degrees: float = 18.0,
) -> dict[str, np.ndarray]:
    """Classify pixels from scene geometry and world/screen distances only."""

    height, width = gbuffer.hit.shape
    kinds = np.full((height, width), "background", dtype=object)
    for mesh_index, mesh in enumerate(scene.meshes):
        kinds[gbuffer.mesh_index == mesh_index] = mesh.kind
    furniture = kinds == "furniture"
    structural = np.isin(kinds, ("wall", "floor", "ceiling", "structure", "glass"))
    normal_cosine = float(np.cos(np.deg2rad(normal_degrees)))
    discontinuity = np.zeros((height, width), dtype=bool)
    structural_neighbor = np.zeros((height, width), dtype=bool)

    for dy in range(-neighbor_radius, neighbor_radius + 1):
        for dx in range(-neighbor_radius, neighbor_radius + 1):
            if dx == 0 and dy == 0:
                continue
            if dx * dx + dy * dy > neighbor_radius * neighbor_radius:
                continue
            shifted_hit = np.zeros_like(gbuffer.hit)
            shifted_depth = np.full_like(gbuffer.depth, np.inf)
            shifted_normal = np.zeros_like(gbuffer.normal)
            shifted_kind = np.full((height, width), "background", dtype=object)
            y0 = max(0, dy)
            y1 = min(height, height + dy)
            x0 = max(0, dx)
            x1 = min(width, width + dx)
            if y1 <= y0 or x1 <= x0:
                continue
            sy0 = max(0, -dy)
            sy1 = min(height, height - dy)
            sx0 = max(0, -dx)
            sx1 = min(width, width - dx)
            shifted_hit[y0:y1, x0:x1] = gbuffer.hit[sy0:sy1, sx0:sx1]
            shifted_depth[y0:y1, x0:x1] = gbuffer.depth[sy0:sy1, sx0:sx1]
            shifted_normal[y0:y1, x0:x1] = gbuffer.normal[sy0:sy1, sx0:sx1]
            shifted_kind[y0:y1, x0:x1] = kinds[sy0:sy1, sx0:sx1]

            both = gbuffer.hit & shifted_hit
            hit_change = gbuffer.hit != shifted_hit
            depth_change = both & (
                np.abs(gbuffer.depth - shifted_depth)
                > np.maximum(depth_tolerance, gbuffer.depth * 0.02)
            )
            cosine = np.einsum("...c,...c->...", gbuffer.normal, shifted_normal)
            normal_change = both & (cosine < normal_cosine)
            kind_change = gbuffer.hit & shifted_hit & (kinds != shifted_kind)
            discontinuity |= hit_change | depth_change | normal_change | kind_change
            structural_neighbor |= both & structural & np.isin(
                shifted_kind, ("wall", "floor", "ceiling", "structure", "glass")
            )

    near_furniture = _dilate(furniture, neighbor_radius)
    furniture_edge = discontinuity & (near_furniture | furniture)
    wall_corner = discontinuity & ~furniture_edge & structural_neighbor
    open_area = ~(furniture_edge | wall_corner)
    return {
        "furniture_edge": furniture_edge,
        "wall_corner": wall_corner,
        "open_area": open_area,
    }


def error_heatmap(signed_luma_error: np.ndarray) -> np.ndarray:
    strength = np.clip(np.abs(signed_luma_error) * 3.0, 0.0, 1.0)
    positive = signed_luma_error >= 0.0
    red_blue = np.zeros((*signed_luma_error.shape, 3), dtype=np.float64)
    red_blue[..., 0] = np.where(positive, 1.0, 1.0 - strength)
    red_blue[..., 1] = 1.0 - strength
    red_blue[..., 2] = np.where(positive, 1.0 - strength, 1.0)
    return red_blue


def analyze_view(
    scene: Scene,
    gbuffer: GBuffer,
    view_id: str,
    preview_display: np.ndarray,
    reference: np.ndarray,
) -> ViewAnalysis:
    preview_display = np.asarray(preview_display, dtype=np.float64)
    signed = luma(preview_display) - luma(reference)
    absolute = np.abs(signed)
    masks = geometry_regions(scene, gbuffer)
    metrics = {
        "view_id": view_id,
        "overall": _metric(absolute, np.ones_like(absolute, dtype=bool)),
        "regions": {},
        "brighter_pixel_count": int((signed > 1.0 / 255.0).sum()),
        "darker_pixel_count": int((signed < -1.0 / 255.0).sum()),
        "signed_luma_sum": float(signed.sum()),
    }
    for name in REGION_NAMES:
        metrics["regions"][name] = _metric(absolute, masks[name])
    return ViewAnalysis(
        view_id=view_id,
        error_signed=signed,
        error_absolute=absolute,
        heatmap_rgb=error_heatmap(signed),
        masks=masks,
        metrics=metrics,
    )


def _metric(absolute_error: np.ndarray, mask: np.ndarray) -> dict:
    values = absolute_error[mask]
    if values.size == 0:
        return {
            "pixel_count": 0,
            "mean_absolute_error": 0.0,
            "over_threshold_ratio": 0.0,
            "max_absolute_error": 0.0,
        }
    return {
        "pixel_count": int(values.size),
        "mean_absolute_error": float(values.mean()),
        "over_threshold_ratio": float((values > 1.0 / 255.0).mean()),
        "max_absolute_error": float(values.max()),
    }


def aggregate_analysis(analyses: dict[str, ViewAnalysis]) -> dict:
    region_totals = {
        name: {"count": 0, "sum": 0.0, "over": 0, "max": 0.0}
        for name in REGION_NAMES
    }
    overall_sum = 0.0
    overall_count = 0
    overall_over = 0
    overall_max = 0.0
    for analysis in analyses.values():
        for name in REGION_NAMES:
            mask = analysis.masks[name]
            values = analysis.error_absolute[mask]
            region_totals[name]["count"] += int(values.size)
            region_totals[name]["sum"] += float(values.sum())
            region_totals[name]["over"] += int((values > 1.0 / 255.0).sum())
            region_totals[name]["max"] = max(
                region_totals[name]["max"], float(values.max()) if values.size else 0.0
            )
        overall_sum += float(analysis.error_absolute.sum())
        overall_count += int(analysis.error_absolute.size)
        overall_over += int((analysis.error_absolute > 1.0 / 255.0).sum())
        overall_max = max(overall_max, float(analysis.error_absolute.max()))
    regions = {}
    for name, totals in region_totals.items():
        count = totals["count"]
        regions[name] = {
            "pixel_count": count,
            "mean_absolute_error": totals["sum"] / count if count else 0.0,
            "over_threshold_ratio": totals["over"] / count if count else 0.0,
            "max_absolute_error": totals["max"],
        }
    return {
        "overall": {
            "pixel_count": overall_count,
            "mean_absolute_error": overall_sum / overall_count if overall_count else 0.0,
            "over_threshold_ratio": overall_over / overall_count if overall_count else 0.0,
            "max_absolute_error": overall_max,
        },
        "regions": regions,
        "threshold": 1.0 / 255.0,
        "region_definition": {
            "neighbor_radius_pixels": 2,
            "world_depth_tolerance": 0.04,
            "normal_discontinuity_degrees": 18.0,
            "priority": ["furniture_edge", "wall_corner", "open_area"],
            "source": "scene geometry and G-buffer only",
        },
    }
