"""Boundary displacement, block-matching optical flow and flicker detection."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from . import config
from .masks import (
    boundary_coords,
    boundary_points_array,
    centroid,
    erode,
    nearest_distances,
)


def _rounded(value: float, ndigits: int = 8) -> float:
    out = round(float(value), ndigits)
    return 0.0 if out == -0.0 else out


def to_gray(rgb: np.ndarray) -> np.ndarray:
    arr = np.asarray(rgb, dtype=np.float64)
    if arr.ndim == 2:
        return arr / 255.0
    return (
        0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    ) / 255.0


def _sample_bilinear(
    field: np.ndarray, xs: np.ndarray, ys: np.ndarray
) -> np.ndarray:
    h, w = field.shape
    x = np.asarray(xs, dtype=np.float64)
    y = np.asarray(ys, dtype=np.float64)
    x0 = np.floor(np.clip(x, 0, w - 1)).astype(np.int64)
    y0 = np.floor(np.clip(y, 0, h - 1)).astype(np.int64)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    wx = np.clip(x - x0, 0, 1)
    wy = np.clip(y - y0, 0, 1)
    return (
        field[y0, x0] * (1 - wx) * (1 - wy)
        + field[y0, x1] * wx * (1 - wy)
        + field[y1, x0] * (1 - wx) * wy
        + field[y1, x1] * wx * wy
    )


def _sample_rgb_bilinear(
    image: np.ndarray, xs: np.ndarray, ys: np.ndarray
) -> np.ndarray:
    return np.stack(
        [_sample_bilinear(image[..., c], xs, ys) for c in range(image.shape[2])],
        axis=1,
    )


def block_flow(
    previous: np.ndarray,
    current: np.ndarray,
    points: np.ndarray,
    *,
    search: int = 4,
    patch_radius: int = 2,
    penalty: float = 0.02,
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic local block-matching flow at requested points.

    Returns ``(flow, sad)`` where ``flow[n] = [dx, dy]`` maps the current
    point to its best match in the previous frame.
    """

    prev = np.asarray(previous, dtype=np.float64)
    cur = np.asarray(current, dtype=np.float64)
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    if pts.size == 0:
        return np.zeros((0, 2), dtype=np.float64), np.zeros((0,), dtype=np.float64)
    pad = search + patch_radius
    prev_p = np.pad(prev, ((pad, pad), (pad, pad), (0, 0)), mode="edge")
    cur_p = np.pad(cur, ((pad, pad), (pad, pad), (0, 0)), mode="edge")
    offsets = [
        (dx, dy)
        for dy in range(-search, search + 1)
        for dx in range(-search, search + 1)
    ]
    offsets_arr = np.asarray(offsets, dtype=np.float64)
    penalty_values = penalty * np.sqrt((offsets_arr ** 2).sum(axis=1))
    flows = np.zeros((len(pts), 2), dtype=np.float64)
    sads = np.zeros((len(pts),), dtype=np.float64)
    for n, (px, py) in enumerate(pts.astype(np.int64) + pad):
        cur_patch = cur_p[py - patch_radius : py + patch_radius + 1,
                         px - patch_radius : px + patch_radius + 1]
        candidates = np.stack(
            [
                prev_p[
                    py + dy - patch_radius : py + dy + patch_radius + 1,
                    px + dx - patch_radius : px + dx + patch_radius + 1,
                ]
                for dx, dy in offsets
            ],
            axis=0,
        )
        sad = np.abs(candidates - cur_patch).mean(axis=(1, 2, 3))
        sad = sad + penalty_values
        best = int(np.argmin(sad))
        flows[n] = offsets_arr[best]
        sads[n] = float(sad[best] - penalty_values[best])
    return flows, sads


def _dense_flow_tv(
    previous: np.ndarray,
    current: np.ndarray,
    mask: np.ndarray,
    *,
    step: int = 4,
    search: int = 3,
) -> tuple[float, int]:
    h, w = mask.shape
    ys_grid = np.arange(step // 2, h, step)
    xs_grid = np.arange(step // 2, w, step)
    gy, gx = np.meshgrid(ys_grid, xs_grid, indexing="ij")
    region = mask.astype(bool) & erode(mask.astype(bool), 2)
    valid = region[gy, gx]
    if np.count_nonzero(valid) < 4:
        return 0.0, int(np.count_nonzero(valid))
    points = np.stack([gx[valid], gy[valid]], axis=1).astype(np.float64)
    flows, _ = block_flow(
        previous,
        current,
        points,
        search=search,
        patch_radius=2,
    )
    grid_u = np.full(gx.shape, np.nan, dtype=np.float64)
    grid_v = np.full(gx.shape, np.nan, dtype=np.float64)
    grid_u[valid] = flows[:, 0]
    grid_v[valid] = flows[:, 1]
    values: list[np.ndarray] = []
    horizontal = np.isfinite(grid_u[:, :-1]) & np.isfinite(grid_u[:, 1:])
    if horizontal.any():
        du = np.abs(grid_u[:, 1:] - grid_u[:, :-1]) + np.abs(
            grid_v[:, 1:] - grid_v[:, :-1]
        )
        values.append(du[horizontal])
    vertical = np.isfinite(grid_u[:-1, :]) & np.isfinite(grid_u[1:, :])
    if vertical.any():
        dv = np.abs(grid_u[1:, :] - grid_u[:-1, :]) + np.abs(
            grid_v[1:, :] - grid_v[:-1, :]
        )
        values.append(dv[vertical])
    if not values:
        return 0.0, int(len(points))
    return float(np.concatenate(values).mean()), int(len(points))


def _boundary_flow_tv(
    previous: np.ndarray,
    current: np.ndarray,
    mask: np.ndarray,
) -> float:
    pts = boundary_points_array(mask)
    center = centroid(mask)
    if pts.size == 0 or center is None:
        return 0.0
    angles = np.arctan2(pts[:, 1] - center[1], pts[:, 0] - center[0])
    order = np.argsort(angles, kind="stable")
    flows, _ = block_flow(previous, current, pts[order], search=4)
    if len(flows) < 2:
        return 0.0
    diffs = np.linalg.norm(flows[1:] - flows[:-1], axis=1)
    if diffs.size > 1:
        diffs = diffs[:-1]
    return float(diffs.mean()) if diffs.size else 0.0


def classify_growth(masks: Iterable[np.ndarray]) -> dict[str, Any]:
    """Classify slow/fast growth from masks alone (truth is never read)."""

    eq_radii: list[float] = []
    for mask in masks:
        area = int(np.count_nonzero(mask))
        if area > 0:
            eq_radii.append(math.sqrt(area / math.pi))
    deltas = np.diff(np.asarray(eq_radii, dtype=np.float64))
    slope = float(np.median(deltas)) if deltas.size else 0.0
    growth = "fast" if slope > 0.35 else "slow"
    return {
        "growth_class": growth,
        "source": "mask_area_median_radius_delta",
        "median_equivalent_radius_delta_px": _rounded(slope),
        "equivalent_radius_series": [_rounded(v) for v in eq_radii],
        "threshold_used": config.thresholds_for(growth).as_dict(),
    }


def analyze_pair(
    previous_frame: np.ndarray,
    current_frame: np.ndarray,
    previous_mask: np.ndarray,
    current_mask: np.ndarray,
    thresholds: config.DriftThresholds,
) -> dict[str, Any]:
    """Detect edit drift between two consecutive editable frames."""

    prev_m = np.asarray(previous_mask, dtype=bool)
    cur_m = np.asarray(current_mask, dtype=bool)
    prev_pts = boundary_points_array(prev_m)
    cur_pts = boundary_points_array(cur_m)
    if cur_pts.size == 0 or prev_pts.size == 0:
        return {
            "flagged": True,
            "reasons": ["empty_boundary"],
            "basis": {
                "boundary_displacement_px": 0.0,
                "boundary_displacement_mean_px": 0.0,
                "boundary_displacement_max_px": 0.0,
                "flow_inconsistency_px": 0.0,
                "flow_inconsistency_max_px": 0.0,
                "flicker_pixels": 0,
                "flicker_ratio": 0.0,
                "flicker_residual_mean": 0.0,
                "flicker_residual_p95": 0.0,
                "flow_tv": 0.0,
                "flow_smoothness": 1.0,
                "area_growth_ratio": 0.0,
                "thresholds": thresholds.as_dict(),
            },
            "boundary_coords": boundary_coords(cur_m),
            "flicker_coords": [],
        }

    displacement, disp_mean, disp_max = nearest_distances(cur_pts, prev_pts)
    disp_p90 = float(np.percentile(displacement, 90))
    disp_p95 = float(np.percentile(displacement, 95))
    prev_area = int(np.count_nonzero(prev_m))
    cur_area = int(np.count_nonzero(cur_m))

    flows, sads = block_flow(previous_frame, current_frame, cur_pts, search=4)
    predicted_previous = cur_pts + flows
    _, flow_mean, flow_max = nearest_distances(predicted_previous, prev_pts)

    warped_previous = _sample_rgb_bilinear(
        previous_frame,
        cur_pts[:, 0] + flows[:, 0],
        cur_pts[:, 1] + flows[:, 1],
    )
    current_rgb = np.asarray(current_frame, dtype=np.float64)[
        cur_pts[:, 1].astype(np.int64), cur_pts[:, 0].astype(np.int64)
    ]
    residual = np.max(np.abs(current_rgb - warped_previous), axis=1)
    residual_threshold = 82.0 if thresholds.name == "slow" else 92.0
    flicker_mask = residual > residual_threshold
    flicker_coords = cur_pts[flicker_mask].astype(int).tolist()
    flicker_pixels = int(np.count_nonzero(flicker_mask))
    flicker_ratio = flicker_pixels / float(max(len(cur_pts), 1))

    flow_tv, flow_points = _dense_flow_tv(
        previous_frame, current_frame, cur_m, step=4, search=3
    )
    if flow_points < 4:
        flow_tv = _boundary_flow_tv(previous_frame, current_frame, cur_m)
    flow_smoothness = 1.0 / (1.0 + flow_tv)

    reasons = []
    if disp_p95 > thresholds.boundary_displacement_px:
        reasons.append("boundary_displacement")
    if flow_mean > thresholds.flow_inconsistency_px:
        reasons.append("flow_inconsistency")
    if (
        flicker_pixels >= thresholds.flicker_pixels
        or flicker_ratio >= thresholds.flicker_ratio
    ):
        reasons.append("flicker")

    return {
        "flagged": bool(reasons),
        "reasons": reasons,
        "basis": {
            "boundary_displacement_px": _rounded(disp_p95),
            "boundary_displacement_mean_px": _rounded(disp_mean),
            "boundary_displacement_p90_px": _rounded(disp_p90),
            "boundary_displacement_max_px": _rounded(disp_max),
            "flow_inconsistency_px": _rounded(flow_mean),
            "flow_inconsistency_max_px": _rounded(flow_max),
            "flicker_pixels": flicker_pixels,
            "flicker_ratio": _rounded(flicker_ratio),
            "flicker_residual_mean": _rounded(
                float(residual.mean()) if residual.size else 0.0
            ),
            "flicker_residual_p95": _rounded(
                float(np.percentile(residual, 95)) if residual.size else 0.0
            ),
            "flicker_residual_threshold": residual_threshold,
            "flow_tv": _rounded(flow_tv),
            "flow_points": flow_points,
            "flow_smoothness": _rounded(flow_smoothness),
            "boundary_points": int(len(cur_pts)),
            "area_previous_px": prev_area,
            "area_current_px": cur_area,
            "area_growth_ratio": _rounded(
                (cur_area - prev_area) / float(max(prev_area, 1))
            ),
            "mean_block_sad": _rounded(float(sads.mean()) if sads.size else 0.0),
            "thresholds": thresholds.as_dict(),
        },
        "boundary_coords": cur_pts.astype(int).tolist(),
        "flicker_coords": flicker_coords[:512],
    }
