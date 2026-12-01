"""Independent reference recomputation and cross-check (requirement 6).

This module re-derives the repaired field with a separate code path:

* its own distance fields to the skeleton polylines;
* its own robust profile fit ``depth = C - G*d`` on observed pixels;
* its own source-owner attribution from ring residuals;
* a dense structure-tensor orientation field from Sobel edge directions;
* a 4-neighbour anisotropic Jacobi diffusion (different stencil and iteration
  scheme from the main 8-neighbour red-black Gauss-Seidel kernel);
* a closed-form skeleton-distance profile ``C - G*d`` used as the model
  baseline for attributing residual differences.

The comparison against the main repair lists the largest discrepancy
positions and tags each as either an implementation/numerical difference
(stencil or solver) or a constraint-setting deviation (orientation/source
attribution).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import PipelineConfig
from .geometry import (
    PolylineDistance,
    binary_dilation,
    box_blur,
    grid_coordinates,
    polyline_distance_field,
    shift_array,
    sobel_gradients,
)
from .schema import Sample


@dataclass
class ReferenceCheck:
    ref_depth: np.ndarray
    model_depth: np.ndarray
    stats: dict[str, Any]
    top_differences: list[dict[str, Any]]
    attribution_summary: dict[str, Any]
    owner_by_hole: dict[str, str | None] = field(default_factory=dict)


def _fit_profiles_independent(sample: Sample, config: PipelineConfig,
                              dist_info: dict[str, PolylineDistance]) -> dict[str, tuple[float, float]]:
    hole = sample.hole_mask.astype(bool)
    finite = np.isfinite(sample.scan_depth)
    masks = [m.astype(bool) for m in sample.stroke_masks]
    junction = np.zeros((sample.height, sample.width), bool)
    for i in range(len(masks)):
        for j in range(i + 1, len(masks)):
            overlap = masks[i] & masks[j]
            if overlap.any():
                junction |= binary_dilation(overlap, config.fit_junction_exclude_radius)
    profiles: dict[str, tuple[float, float]] = {}
    for k, spec in enumerate(sample.strokes):
        fit_mask = masks[k] & finite & ~hole & ~junction
        d = dist_info[spec.stroke_id].distance[fit_mask]
        u = sample.scan_depth[fit_mask]
        design = np.column_stack([np.ones_like(d), -d])
        coef, *_ = np.linalg.lstsq(design, u, rcond=None)
        profiles[spec.stroke_id] = (float(coef[0]), max(float(coef[1]), 0.0))
    return profiles


def _structure_tensor_orientation(mask: np.ndarray) -> np.ndarray:
    """Dense line-orientation angle (deg, [0,180)) from a mask's Sobel tensor."""
    gx, gy = sobel_gradients(mask.astype(np.float64))
    jxx = box_blur(gx * gx, radius=2)
    jyy = box_blur(gy * gy, radius=2)
    jxy = box_blur(gx * gy, radius=2)
    # Edge direction is perpendicular to gradient; orientation of the edge line:
    # theta = 0.5 * atan2(2*Jxy, Jxx - Jyy) + 90 deg (unoriented).
    angle = 0.5 * np.degrees(np.arctan2(2.0 * jxy, jxx - jyy)) + 90.0
    return angle % 180.0


def _jacobi_4neighbour(u: np.ndarray, unknown: np.ndarray, theta: np.ndarray,
                       config: PipelineConfig) -> tuple[np.ndarray, int, float]:
    """4-neighbour anisotropic Jacobi solve with per-pixel tensor orientation."""
    height, width = u.shape
    ratio = config.anisotropy_ratio
    available = np.isfinite(u)
    # Precompute per-offset weights from the local orientation at each pixel.
    angles = np.deg2rad(theta)
    tx = np.cos(angles)
    ty = np.sin(angles)
    nx = -np.sin(angles)
    ny = np.cos(angles)
    offsets = [(-1, 0), (1, 0), (0, -1), (0, 1)]
    weight_maps: dict[tuple[int, int], np.ndarray] = {}
    weight_sum = np.zeros((height, width))
    for dy, dx in offsets:
        length = float(np.hypot(dx, dy))
        ux, uy = dx / length, dy / length
        parallel = (tx * ux + ty * uy) ** 2
        perpendicular = (nx * ux + ny * uy) ** 2
        w = (ratio * parallel + perpendicular) / (length * length)
        weight_maps[(dy, dx)] = w
        weight_sum += w
    weight_maps = {offset: w / np.maximum(weight_sum, 1e-30) for offset, w in weight_maps.items()}

    iterations = 0
    last_change = float("inf")
    for iteration in range(config.max_iterations):
        accumulator = np.zeros_like(u)
        wsum = np.zeros_like(u)
        for (dy, dx), wmap in weight_maps.items():
            neighbour = shift_array(u, dy, dx, fill=np.nan)
            neighbour_avail = shift_array(available, dy, dx, fill=False).astype(np.float64)
            safe = np.where(neighbour_avail > 0, np.nan_to_num(neighbour, nan=0.0), 0.0)
            accumulator += wmap * safe
            wsum += wmap * neighbour_avail
        new_u = accumulator / np.maximum(wsum, 1e-30)
        change = float(np.max(np.abs(new_u[unknown] - u[unknown]))) if unknown.any() else 0.0
        u[unknown] = new_u[unknown]
        iterations = iteration + 1
        last_change = change
        if change < config.convergence_tol:
            break
    return u, iterations, last_change


def reference_recompute(
    sample: Sample,
    component_map: np.ndarray,
    main_depth: np.ndarray,
    main_fills: list[Any],
    config: PipelineConfig,
) -> ReferenceCheck:
    """Independent recomputation and pixel-wise comparison against main."""
    xs, ys = grid_coordinates(sample.height, sample.width)
    dist_info = {
        spec.stroke_id: polyline_distance_field(xs, ys, spec.polyline)
        for spec in sample.strokes
    }
    profiles = _fit_profiles_independent(sample, config, dist_info)
    masks = [m.astype(bool) for m in sample.stroke_masks]
    cover = sample.cover_mask.astype(bool)
    finite = np.isfinite(sample.scan_depth)
    background_sources = ~cover & finite
    background_level = float(np.median(sample.scan_depth[background_sources])) \
        if background_sources.any() else float(sample.background_depth)

    ref_depth = sample.scan_depth.copy()
    model_depth = sample.scan_depth.copy()
    count = int(component_map.max())
    owner_by_hole: dict[str, str | None] = {}

    main_owner_by_index = {fill.hole_index: fill.diffusion_owner for fill in main_fills}
    main_theta_by_index = {fill.hole_index: fill.kernel_axis_deg for fill in main_fills}

    for hole_index in range(1, count + 1):
        comp = component_map == hole_index
        ys_c, xs_c = np.nonzero(comp)
        y0, y1 = int(ys_c.min()), int(ys_c.max())
        x0, x1 = int(xs_c.min()), int(xs_c.max())
        margin = 2
        cy0, cy1 = max(0, y0 - margin), min(sample.height, y1 + margin + 1)
        cx0, cx1 = max(0, x0 - margin), min(sample.width, x1 + margin + 1)
        comp_crop = comp[cy0:cy1, cx0:cx1]
        scan_crop = sample.scan_depth[cy0:cy1, cx0:cx1]

        # Independent owner decision: overlap counts first, ring residual tie-break.
        candidates = []
        ring1 = binary_dilation(comp, 1) & ~comp
        for k, spec in enumerate(sample.strokes):
            overlap_count = int((comp & masks[k]).sum())
            ring_k = ring1 & masks[k] & finite
            residual = None
            if int(ring_k.sum()) >= 5:
                c_g, g = profiles[spec.stroke_id]
                residual = float(np.median(np.abs(
                    sample.scan_depth[ring_k] - (c_g - g * dist_info[spec.stroke_id].distance[ring_k]))))
            candidates.append((spec.stroke_id, overlap_count, residual))
        with_overlap = [c for c in candidates if c[1] > 0]
        if with_overlap:
            best_overlap = max(c[1] for c in with_overlap)
            tied = [c for c in with_overlap if c[1] == best_overlap]
            residual_known = [c for c in tied if c[2] is not None]
            if residual_known:
                owner = min(residual_known, key=lambda c: c[2])[0]
            else:
                owner = tied[0][0]
            kind = "intra_stroke"
        else:
            owner = None
            kind = "background_side"
        hole_id = f"H{hole_index:02d}"
        owner_by_hole[hole_id] = owner

        if kind == "background_side":
            domain = background_sources[cy0:cy1, cx0:cx1]
            u_crop = np.where(domain, scan_crop, np.nan)
            u_crop[comp_crop] = background_level
            theta_crop = np.full(comp_crop.shape, 0.0)
            model_depth[comp] = background_level
        else:
            owner_index = next(i for i, s in enumerate(sample.strokes) if s.stroke_id == owner)
            c_g, g = profiles[owner]
            d_owner = dist_info[owner].distance
            owner_domain = masks[owner_index] & finite
            domain_crop = owner_domain[cy0:cy1, cx0:cx1]
            u_crop = np.where(domain_crop, scan_crop, np.nan)
            anchor = comp & (d_owner <= config.anchor_distance)
            anchor_crop = anchor[cy0:cy1, cx0:cx1]
            u_crop[anchor_crop] = (c_g - g * d_owner[cy0:cy1, cx0:cx1])[anchor_crop]
            unknown_crop = comp_crop & ~anchor_crop
            u_crop[unknown_crop] = c_g

            # Dense edge-direction orientation from the owner bitmap structure tensor.
            theta_field = _structure_tensor_orientation(masks[owner_index].astype(np.float64))
            theta_crop = theta_field[cy0:cy1, cx0:cx1]
            # Where the structure tensor has no edge response (interior), fall back
            # to the skeleton tangent (independent geometry estimate).
            skel_angle = np.degrees(np.arctan2(
                dist_info[owner].tangent_y, dist_info[owner].tangent_x)) % 180.0
            edge_strength = np.hypot(*sobel_gradients(masks[owner_index].astype(np.float64)))
            strong_edge = box_blur(edge_strength, radius=2) > 0.05
            theta_crop = np.where(strong_edge[cy0:cy1, cx0:cx1], theta_crop,
                                  skel_angle[cy0:cy1, cx0:cx1])

            model_values = c_g - g * d_owner[comp]
            model_depth[comp] = model_values

        unknown_crop = comp_crop if kind == "background_side" else unknown_crop
        u_solved, _, _ = _jacobi_4neighbour(u_crop, unknown_crop, theta_crop, config)
        ref_depth[comp] = u_solved[comp_crop]

    # ---- pixel-wise comparison over all void pixels ----
    hole = sample.hole_mask.astype(bool)
    main_vals = main_depth[hole]
    ref_vals = ref_depth[hole]
    model_vals = model_depth[hole]
    diff_main_ref = np.abs(main_vals - ref_vals)
    stats = {
        "compared_pixels": int(hole.sum()),
        "main_vs_ref_max_abs": float(diff_main_ref.max()),
        "main_vs_ref_mean_abs": float(diff_main_ref.mean()),
        "main_vs_ref_rmse": float(np.sqrt(np.mean((main_vals - ref_vals) ** 2))),
        "main_vs_model_max_abs": float(np.max(np.abs(main_vals - model_vals))),
        "ref_vs_model_max_abs": float(np.max(np.abs(ref_vals - model_vals))),
        "threshold_max_abs": config.reference_max_diff,
        "within_threshold": bool(diff_main_ref.max() <= config.reference_max_diff),
    }

    top_indices = np.argsort(diff_main_ref)[::-1][: config.reference_top_k]
    top_differences: list[dict[str, Any]] = []
    hole_ys, hole_xs = np.nonzero(hole)
    for rank, flat_index in enumerate(top_indices):
        y = int(hole_ys[flat_index])
        x = int(hole_xs[flat_index])
        m = float(main_depth[y, x])
        r = float(ref_depth[y, x])
        model = float(model_depth[y, x])
        d_m_model = abs(m - model)
        d_r_model = abs(r - model)
        main_owner = None
        main_theta = None
        for fill in main_fills:
            comp_f = component_map == fill.hole_index
            if comp_f[y, x]:
                main_owner = fill.diffusion_owner
                main_theta = fill.kernel_axis_deg
                break
        ref_owner = None
        for hid, owner in owner_by_hole.items():
            idx = int(hid[1:])
            if (component_map == idx)[y, x]:
                ref_owner = owner
                break
        owner_agree = main_owner == ref_owner
        if not owner_agree:
            attribution = "constraint:source_attribution"
            reason = (f"main attributes this pixel to {main_owner!r} but the independent "
                      f"reference to {ref_owner!r}; source-owner constraint setting differs")
        elif d_m_model > 2.0 * max(d_r_model, 1e-12) and d_m_model > 5e-4:
            attribution = "implementation:main_kernel_discretization"
            reason = ("the independent 4-neighbour reference tracks the closed-form "
                      "skeleton-distance profile much more closely; the main 8-neighbour "
                      "red-black kernel residual is a stencil/boundary discretization effect")
        elif d_r_model > 2.0 * max(d_m_model, 1e-12) and d_r_model > 5e-4:
            attribution = "implementation:reference_solver_discretization"
            reason = ("the main kernel tracks the profile more closely; the reference "
                      "4-neighbour Jacobi residual is solver/stencil discretization")
        elif max(d_m_model, d_r_model) <= 0.01 and stats["main_vs_ref_max_abs"] <= config.reference_max_diff:
            attribution = "implementation:stencil_or_solver"
            reason = ("both independent solvers track the skeleton-distance/edge-direction "
                      "model within tolerance and agree on source owner; the remaining gap is "
                      "numerical/stencil difference (8-neighbour red-black GS vs 4-neighbour "
                      "Jacobi plus boundary renormalization)")
        else:
            attribution = "constraint:orientation_or_source_setting"
            reason = ("both implementations deviate materially from the profile model at this "
                      "position; review orientation weighting or source-owner constraint settings")
        top_differences.append({
            "rank": rank + 1,
            "y": y, "x": x,
            "main_depth": round(m, 12),
            "reference_depth": round(r, 12),
            "model_profile_depth": round(model, 12),
            "abs_diff_main_ref": round(float(abs(m - r)), 12),
            "abs_main_minus_model": round(d_m_model, 12),
            "abs_reference_minus_model": round(d_r_model, 12),
            "main_owner": main_owner,
            "reference_owner": ref_owner,
            "owner_agreement": bool(owner_agree),
            "main_kernel_axis_deg": main_theta,
            "attribution": attribution,
            "attribution_reason": reason,
        })

    counts: dict[str, int] = {}
    for item in top_differences:
        counts[item["attribution"]] = counts.get(item["attribution"], 0) + 1
    all_owners_agree = all(
        main_fills[i].diffusion_owner == owner_by_hole[f"H{main_fills[i].hole_index:02d}"]
        for i in range(len(main_fills)))
    implementation_tags = {tag for tag in counts if tag.startswith("implementation:")}
    constraint_tags = {tag for tag in counts if tag.startswith("constraint:")}
    if stats["main_vs_ref_max_abs"] <= config.reference_max_diff and \
            stats["main_vs_model_max_abs"] < 0.02:
        conclusion = (
            "main and independent reference agree within tolerance; residual top differences "
            "are attributable to diffusion implementation (stencil/solver numerics), not to "
            "constraint-setting bias (both track the skeleton-distance/edge-direction model).")
        error_source = "implementation"
    else:
        conclusion = (
            "non-trivial discrepancy detected; inspect top positions: positions where one solver "
            "matches the profile model isolate implementation error; positions where both deviate "
            "indicate orientation/source constraint setting differences.")
        error_source = "constraint_review_required" if constraint_tags else "implementation"
    attribution_summary = {
        "top_position_attribution_counts": counts,
        "root_cause_conclusion": conclusion,
        "error_source_classification": error_source,
        "source_owner_attribution_agreement": bool(all_owners_agree),
        "implementation_tags": sorted(implementation_tags),
        "constraint_tags": sorted(constraint_tags),
        "main_scheme": "8-neighbour anisotropic weighted averaging, red-black Gauss-Seidel",
        "reference_scheme": "4-neighbour anisotropic Jacobi with structure-tensor orientation + "
                            "independent profile/owner recomputation and closed-form distance model",
    }
    return ReferenceCheck(ref_depth=ref_depth, model_depth=model_depth, stats=stats,
                          top_differences=top_differences,
                          attribution_summary=attribution_summary,
                          owner_by_hole=owner_by_hole)
