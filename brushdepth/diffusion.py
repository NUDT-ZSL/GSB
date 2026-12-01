"""Main repair kernel: skeleton-seeded anisotropic diffusion into voids.

The forward depth model of the generator is a per-stroke linear roof
``u = C - G * dist(p, skeleton)``.  Because the 8-neighbour kernel weights
are centrally symmetric and the roof is linear on each side of the skeleton,
the true field is an exact fixed point of the weighted averaging update;
pinning skeleton pixels as source anchors resolves the roof kink.  Red-black
Gauss-Seidel iteration therefore recovers hole depths to numerical precision
on the generated samples (and stays within tolerance under small scan noise).

Source provenance is enforced per hole:

* ``background_side`` holes only receive background observed sources; stroke
  pixels are never allowed to contribute into them (and vice versa the stroke
  diffusion only uses the owning stroke bitmap domain, so background depth can
  never bleed into a stroke hole).
* ``intra_stroke`` holes use the attributed owner stroke domain plus skeleton
  anchors with the fitted centre depth.  At junction-core voids the owner is
  identified from which stroke profile best explains the surrounding observed
  depths (the covering/top stroke in the synthetic model).

The kernel axis is the local edge/skeleton orientation reported by
:mod:`brushdepth.classify`, giving strong propagation along the stroke flow
and suppressed coupling across the junction normal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .classify import HoleClassification, KIND_BACKGROUND, KIND_INTRA
from .config import PipelineConfig
from .geometry import PolylineDistance, binary_dilation, shift_array
from .schema import Sample


@dataclass
class StrokeProfile:
    stroke_id: str
    center_depth: float
    gradient: float
    n_fit: int
    rmse: float

    def model(self, distance: np.ndarray) -> np.ndarray:
        return self.center_depth - self.gradient * distance


@dataclass
class HoleFill:
    hole_id: str
    hole_index: int
    kind: str
    geometry_owner: str | None
    diffusion_owner: str | None
    attribution: dict[str, Any]
    kernel_axis_deg: float
    orientation_source: str
    anisotropy_ratio_used: float
    iterations: int
    final_max_change: float
    anchor_pixels: list[list[int]]
    source_pixels: list[dict[str, Any]]
    filled_depth: list[dict[str, Any]]
    fill_max_value: float
    fill_min_value: float

    def to_snapshot_record(self, sample_id: str) -> dict[str, Any]:
        return {
            "schema": "brushdepth-snapshot/v1",
            "sample_id": sample_id,
            "hole_id": self.hole_id,
            "hole_index": self.hole_index,
            "kind": self.kind,
            "geometry_owner_stroke": self.geometry_owner,
            "diffusion_owner_stroke": self.diffusion_owner,
            "source_attribution": self.attribution,
            "kernel_axis_deg": self.kernel_axis_deg,
            "orientation_source": self.orientation_source,
            "anisotropy_ratio_used": self.anisotropy_ratio_used,
            "iterations": self.iterations,
            "final_max_change": self.final_max_change,
            "diffusion_constraints": {
                "anisotropy_ratio": self.anisotropy_ratio_used,
                "stencil": "8-neighbour centrally symmetric red-black Gauss-Seidel",
                "background_sources_allowed_into_stroke": False,
            },
            "skeleton_anchor_pixels": self.anchor_pixels,
            "diffusion_source_pixels": self.source_pixels,
            "repaired_hole_depth": self.filled_depth,
        }


@dataclass
class RepairResult:
    depth: np.ndarray
    profiles: dict[str, StrokeProfile]
    background_level: float
    fills: list[HoleFill] = field(default_factory=list)
    naive_depth: np.ndarray | None = None
    naive_fills: list[dict[str, Any]] = field(default_factory=list)


def kernel_weights(theta_deg: float, anisotropy_ratio: float) -> dict[tuple[int, int], float]:
    """Normalised 8-neighbour weights for a tensor whose major axis is ``theta``.

    ``theta`` is measured in pixel xy coordinates (x = column, y = row).
    Weights are centrally symmetric (``w(dy,dx) == w(-dy,-dx)``), which is the
    property that makes linear depth fields exact fixed points.
    """
    theta = np.deg2rad(theta_deg)
    tx, ty = np.cos(theta), np.sin(theta)
    nx, ny = -np.sin(theta), np.cos(theta)
    raw: dict[tuple[int, int], float] = {}
    total = 0.0
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            length = float(np.hypot(dx, dy))
            ux, uy = dx / length, dy / length  # unit offset in xy (x=col, y=row)
            parallel = (tx * ux + ty * uy) ** 2
            perpendicular = (nx * ux + ny * uy) ** 2
            weight = (anisotropy_ratio * parallel + perpendicular) / (length * length)
            raw[(dy, dx)] = float(weight)
            total += weight
    return {offset: weight / total for offset, weight in raw.items()}


def fit_stroke_profiles(
    sample: Sample,
    config: PipelineConfig,
    dist_info: dict[str, PolylineDistance],
) -> dict[str, StrokeProfile]:
    """Fit ``depth = C - G*d`` for each stroke from observed sole-coverage pixels."""
    hole = sample.hole_mask.astype(bool)
    finite = np.isfinite(sample.scan_depth)
    junction_zone = np.zeros((sample.height, sample.width), dtype=bool)
    masks = [m.astype(bool) for m in sample.stroke_masks]
    for i in range(len(masks)):
        for j in range(i + 1, len(masks)):
            overlap = masks[i] & masks[j]
            if overlap.any():
                junction_zone |= binary_dilation(overlap, config.fit_junction_exclude_radius)

    profiles: dict[str, StrokeProfile] = {}
    for k, spec in enumerate(sample.strokes):
        info: PolylineDistance = dist_info[spec.stroke_id]
        distance = info.distance
        fit_mask = masks[k] & finite & ~hole & ~junction_zone
        n_fit = int(fit_mask.sum())
        if n_fit >= config.fit_min_pixels:
            d_values = distance[fit_mask]
            u_values = sample.scan_depth[fit_mask]
            design = np.column_stack([np.ones_like(d_values), -d_values])
            coef, *_ = np.linalg.lstsq(design, u_values, rcond=None)
            center, gradient = float(coef[0]), float(coef[1])
            predicted = center - gradient * d_values
            rmse = float(np.sqrt(np.mean((u_values - predicted) ** 2)))
        else:
            center = float(np.median(sample.scan_depth[masks[k] & finite]))
            gradient = 0.02
            rmse = float("nan")
        profiles[spec.stroke_id] = StrokeProfile(
            stroke_id=spec.stroke_id, center_depth=center, gradient=max(gradient, 0.0),
            n_fit=n_fit, rmse=rmse)
    return profiles
def _rb_gauss_seidel(u: np.ndarray, unknown: np.ndarray, theta_deg: float,
                     config: PipelineConfig,
                     anisotropy_ratio: float | None = None) -> tuple[np.ndarray, int, float]:
    """Vectorised red-black Gauss-Seidel weighted-average solve on a crop."""
    height, width = u.shape
    yy, xx = np.mgrid[0:height, 0:width]
    parity = (yy + xx) & 1
    ratio = config.anisotropy_ratio if anisotropy_ratio is None else anisotropy_ratio
    weights = kernel_weights(theta_deg, ratio)
    available = np.isfinite(u)
    iterations = 0
    last_change = float("inf")
    for iteration in range(config.max_iterations):
        max_change = 0.0
        for parity_value in (0, 1):
            target = unknown & (parity == parity_value)
            if not bool(target.any()):
                continue
            accumulator = np.zeros((height, width), dtype=np.float64)
            weight_sum = np.zeros((height, width), dtype=np.float64)
            for (dy, dx), weight in weights.items():
                neighbour = shift_array(u, dy, dx, fill=np.nan)
                neighbour_available = shift_array(available, dy, dx, fill=False).astype(np.float64)
                safe_neighbour = np.where(neighbour_available > 0,
                                         np.nan_to_num(neighbour, nan=0.0), 0.0)
                accumulator += weight * safe_neighbour
                weight_sum += weight * neighbour_available
            new_values = accumulator / np.maximum(weight_sum, 1e-30)
            change = float(np.max(np.abs(new_values[target] - u[target])))
            max_change = max(max_change, change)
            u[target] = new_values[target]
        iterations = iteration + 1
        last_change = max_change
        if max_change < config.convergence_tol:
            break
    return u, iterations, last_change


def repair_sample(
    sample: Sample,
    classifications: list[HoleClassification],
    component_map: np.ndarray,
    config: PipelineConfig,
    dist_info: dict[str, PolylineDistance] | None = None,
    *,
    run_naive_baseline: bool = True,
) -> RepairResult:
    """Run the constrained anisotropic repair for every hole component."""
    if dist_info is None:
        from .classify import compute_distance_info

        dist_info = compute_distance_info(sample)
    profiles = fit_stroke_profiles(sample, config, dist_info)
    cover = sample.cover_mask.astype(bool)
    hole_bool = sample.hole_mask.astype(bool)
    finite_scan = np.isfinite(sample.scan_depth)
    background_sources = ~cover & finite_scan
    background_level = float(np.median(sample.scan_depth[background_sources])) \
        if background_sources.any() else float(sample.background_depth)

    repaired = sample.scan_depth.copy()
    fills: list[HoleFill] = []
    masks = [m.astype(bool) for m in sample.stroke_masks]
    id_to_index = {spec.stroke_id: i for i, spec in enumerate(sample.strokes)}

    for classification in classifications:
        hole_index = classification.hole_index
        comp = component_map == hole_index
        ys, xs = np.nonzero(comp)
        y0, y1 = int(ys.min()), int(ys.max())
        x0, x1 = int(xs.min()), int(xs.max())
        margin = 2
        cy0, cy1 = max(0, y0 - margin), min(sample.height, y1 + margin + 1)
        cx0, cx1 = max(0, x0 - margin), min(sample.width, x1 + margin + 1)

        comp_crop = comp[cy0:cy1, cx0:cx1]
        scan_crop = sample.scan_depth[cy0:cy1, cx0:cx1]
        theta = float(classification.orientation["kernel_axis_deg"])
        ring1 = binary_dilation(comp, 1) & ~comp

        attribution: dict[str, Any] = {
            "method": "median residual of ring observed depths against fitted stroke roof profiles",
            "candidates": [],
            "chosen": None,
            "geometry_owner": classification.owner_stroke,
        }

        anchor_pixels: list[list[int]] = []
        source_pixel_records: list[dict[str, Any]] = []

        if classification.kind == KIND_BACKGROUND:
            domain_crop = background_sources[cy0:cy1, cx0:cx1]
            u_crop = np.where(domain_crop, scan_crop, np.nan)
            unknown_crop = comp_crop.copy()
            u_crop[unknown_crop] = background_level
            diffusion_owner = None
            source_domain = background_sources
            attribution["chosen"] = "background"
            attribution["reason"] = "background-side hole: only background observed pixels are sources"
        else:
            geometry_owner = classification.owner_stroke or classification.nearest_stroke
            candidates: list[dict[str, Any]] = []
            ring_src_global = ring1 & finite_scan
            for sid, profile in profiles.items():
                k = id_to_index[sid]
                d_field = dist_info[sid].distance
                ring_k = ring_src_global & masks[k]
                residual = None
                if int(ring_k.sum()) >= 5:
                    residual = float(np.median(np.abs(
                        sample.scan_depth[ring_k] - profile.model(d_field[ring_k]))))
                candidates.append({
                    "stroke_id": sid,
                    "ring_source_pixels": int((ring1 & masks[k] & finite_scan).sum()),
                    "profile_median_residual": None if residual is None else round(residual, 8),
                })
            valid = [c for c in candidates if c["profile_median_residual"] is not None]
            best = min(valid, key=lambda c: c["profile_median_residual"]) if valid else None
            if best is not None and best["profile_median_residual"] <= config.source_attribution_max_residual:
                diffusion_owner = best["stroke_id"]
                attribution["chosen"] = diffusion_owner
                attribution["rule"] = (
                    f"min ring residual {best['profile_median_residual']:.2e} <= "
                    f"{config.source_attribution_max_residual}")
            else:
                diffusion_owner = geometry_owner
                attribution["chosen"] = diffusion_owner
                attribution["rule"] = "residual attribution inconclusive; fall back to geometry owner"
            attribution["candidates"] = candidates

            owner_index = id_to_index[diffusion_owner]
            owner_profile = profiles[diffusion_owner]
            d_owner = dist_info[diffusion_owner].distance
            owner_domain = masks[owner_index] & finite_scan
            domain_crop = owner_domain[cy0:cy1, cx0:cx1]
            u_crop = np.where(domain_crop, scan_crop, np.nan)

            anchor_global = comp & (d_owner <= config.anchor_distance)
            anchor_crop = anchor_global[cy0:cy1, cx0:cx1]
            anchor_ys, anchor_xs = np.nonzero(anchor_global)
            anchor_pixels = [[int(y), int(x)] for y, x in zip(anchor_ys, anchor_xs)]
            anchor_model_crop = owner_profile.model(d_owner[cy0:cy1, cx0:cx1])
            u_crop[anchor_crop] = anchor_model_crop[anchor_crop]

            unknown_crop = comp_crop & ~anchor_crop
            u_crop[unknown_crop] = owner_profile.center_depth
            source_domain = owner_domain

            anchor_values = {
                (int(y), int(x)): round(float(owner_profile.model(d_owner[y, x])), 6)
                for y, x in zip(anchor_ys, anchor_xs)
            }
            for y, x in anchor_pixels:
                source_pixel_records.append({
                    "y": y, "x": x, "role": "skeleton_anchor",
                    "depth": anchor_values[(y, x)],
                })

        solve_ratio = 1.0 if classification.kind == KIND_BACKGROUND else config.anisotropy_ratio
        u_solved, iterations, final_change = _rb_gauss_seidel(
            u_crop, unknown_crop, theta, config, anisotropy_ratio=solve_ratio)

        comp_values = u_solved[comp_crop]
        repaired[comp] = comp_values

        ring_source_pixels = ring1 & source_domain
        ry, rx = np.nonzero(ring_source_pixels)
        for y, x in zip(ry, rx):
            source_pixel_records.append({
                "y": int(y), "x": int(x), "role": "observed",
                "depth": round(float(sample.scan_depth[y, x]), 6),
            })
        source_pixel_records.sort(key=lambda item: (item["y"], item["x"], item["role"]))

        filled_records = [
            {"y": int(y), "x": int(x), "value": round(float(value), 9)}
            for (y, x), value in zip(zip(ys, xs), comp_values)
        ]
        fills.append(HoleFill(
            hole_id=classification.hole_id,
            hole_index=hole_index,
            kind=classification.kind,
            geometry_owner=classification.owner_stroke,
            diffusion_owner=diffusion_owner,
            attribution=attribution,
            kernel_axis_deg=theta,
            orientation_source=classification.orientation["orientation_source"],
            anisotropy_ratio_used=solve_ratio,
            iterations=iterations,
            final_max_change=float(final_change),
            anchor_pixels=anchor_pixels,
            source_pixels=source_pixel_records,
            filled_depth=filled_records,
            fill_max_value=float(comp_values.max()),
            fill_min_value=float(comp_values.min()),
        ))

    result = RepairResult(depth=repaired, profiles=profiles,
                          background_level=background_level, fills=fills)
    if run_naive_baseline:
        result.naive_depth, result.naive_fills = naive_unconstrained_repair(
            sample, component_map, config)
    return result


def naive_unconstrained_repair(
    sample: Sample,
    component_map: np.ndarray,
    config: PipelineConfig,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Diagnostic baseline: isotropic diffusion with ALL observed pixels as sources.

    This intentionally reproduces the unsafe practice described in the task:
    no source-provenance restriction and no edge-direction weighting.  It is
    used only by the diagnostics report to quantify why the constrained
    kernel is needed.
    """
    repaired = sample.scan_depth.copy()
    finite = np.isfinite(sample.scan_depth)
    count = int(component_map.max())
    records: list[dict[str, Any]] = []
    for hole_index in range(1, count + 1):
        comp = component_map == hole_index
        ys, xs = np.nonzero(comp)
        y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
        margin = 2
        cy0, cy1 = max(0, y0 - margin), min(sample.height, y1 + margin + 1)
        cx0, cx1 = max(0, x0 - margin), min(sample.width, x1 + margin + 1)
        comp_crop = comp[cy0:cy1, cx0:cx1]
        scan_crop = sample.scan_depth[cy0:cy1, cx0:cx1]
        finite_crop = finite[cy0:cy1, cx0:cx1]
        u_crop = np.where(finite_crop, scan_crop, np.nan)
        u_crop[comp_crop] = float(np.nanmean(scan_crop[finite_crop])) if finite_crop.any() else 0.0
        u_solved, iterations, change = _rb_gauss_seidel(
            u_crop, comp_crop, theta_deg=0.0, config=PipelineConfig(
                anisotropy_ratio=1.0, max_iterations=config.max_iterations,
                convergence_tol=config.convergence_tol))
        repaired[comp] = u_solved[comp_crop]
        records.append({"hole_index": hole_index, "iterations": iterations,
                        "final_max_change": float(change)})
    return repaired, records
