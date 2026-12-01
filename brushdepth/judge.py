"""Overlap-order judgment for adjacent stroke pairs (requirement 5).

For each annotated adjacent pair the kernel derives, from the repaired depth
field and the stroke bitmaps only:

* ``mean_depth_a / mean_depth_b`` over the two exposed stroke arms adjacent
  to the overlap junction (the "two sides" of the junction);
* ``junction_normal_gradient``: signed normal finite difference sampled across
  the stroke-mask boundary segments that lie inside the other stroke, using
  Sobel edge normals (local edge direction).  The sign convention is positive
  when side B is higher across the interface (B is the covering/later stroke);
* participating pixel counts for every statistic.

A deterministic two-signal score combines the mean contrast and the gradient
contrast.  The result is compared with the human order by the verification
layer; any reversed pair carries the full evidence bundle.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import PipelineConfig
from .geometry import binary_dilation, binary_erosion, sobel_gradients
from .schema import Sample


def sample_bilinear(field: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear sampling of ``field[round-indexed by (y, x)]`` at float ``(x, y)``."""
    height, width = field.shape
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = x - x0
    fy = y - y0
    x1 = x0 + 1
    y1 = y0 + 1
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y1, 0, height - 1)
    v00 = field[y0c, x0c]
    v01 = field[y0c, x1c]
    v10 = field[y1c, x0c]
    v11 = field[y1c, x1c]
    top = v00 * (1.0 - fx) + v01 * fx
    bottom = v10 * (1.0 - fx) + v11 * fx
    return top * (1.0 - fy) + bottom * fy


def _edge_interface_contrast(
    owner_mask: np.ndarray,
    other_mask: np.ndarray,
    depth: np.ndarray,
    config: PipelineConfig,
) -> dict[str, Any] | None:
    """Measure depth contrast across ``owner``'s boundary inside ``other``.

    Returns mean ``u_inside_owner - u_outside_owner`` depth contrast and the
    corresponding outward-normal finite-difference gradient (positive when
    the owner side is higher, i.e. the owner appears to be on top).
    """
    gradient_x, gradient_y = sobel_gradients(owner_mask.astype(np.float64))
    magnitude = np.hypot(gradient_x, gradient_y)
    boundary = owner_mask & ~binary_erosion(owner_mask, 1)
    points = boundary & other_mask & (magnitude > 0.15)
    ys, xs = np.nonzero(points)
    count = int(ys.size)
    if count < 8:
        return None

    gx = gradient_x[ys, xs]
    gy = gradient_y[ys, xs]
    norm = np.maximum(magnitude[ys, xs], 1e-6)
    outward_x = -gx / norm   # Sobel points toward increasing mask (inward)
    outward_y = -gy / norm
    delta = config.edge_sample_delta

    px = xs.astype(np.float64)
    py = ys.astype(np.float64)
    inside_x = px - outward_x * delta
    inside_y = py - outward_y * delta
    outside_x = px + outward_x * delta
    outside_y = py + outward_y * delta
    u_inside = sample_bilinear(depth, inside_x, inside_y)
    u_outside = sample_bilinear(depth, outside_x, outside_y)
    contrast = u_inside - u_outside
    normal_gradient = contrast / (2.0 * delta)
    return {
        "sample_pixels": count,
        "mean_inside_depth": float(np.mean(u_inside)),
        "mean_outside_depth": float(np.mean(u_outside)),
        "mean_contrast_inside_minus_outside": float(np.mean(contrast)),
        "mean_normal_gradient": float(np.mean(normal_gradient)),
        "gradient_std": float(np.std(normal_gradient)),
    }


def judge_one_pair(
    sample: Sample,
    pair_spec,
    depth: np.ndarray,
    config: PipelineConfig,
) -> dict[str, Any]:
    ids = [stroke.stroke_id for stroke in sample.strokes]
    ia = ids.index(pair_spec.stroke_a)
    ib = ids.index(pair_spec.stroke_b)
    mask_a = sample.stroke_masks[ia].astype(bool)
    mask_b = sample.stroke_masks[ib].astype(bool)

    overlap = mask_a & mask_b
    overlap_pixels = int(overlap.sum())
    junction_zone = binary_dilation(overlap, config.side_band) if overlap_pixels else \
        binary_dilation(mask_a | mask_b, config.side_band)
    side_a = mask_a & junction_zone & ~mask_b
    side_b = mask_b & junction_zone & ~mask_a
    if int(side_a.sum()) < 16:
        side_a = mask_a & binary_dilation(overlap, config.side_band + 4)
    if int(side_b.sum()) < 16:
        side_b = mask_b & binary_dilation(overlap, config.side_band + 4)

    mean_a = float(depth[side_a].mean()) if side_a.any() else float("nan")
    mean_b = float(depth[side_b].mean()) if side_b.any() else float("nan")
    pixels_a = int(side_a.sum())
    pixels_b = int(side_b.sum())
    mean_diff = mean_b - mean_a if np.isfinite(mean_a) and np.isfinite(mean_b) else float("nan")

    edge_a = _edge_interface_contrast(mask_a, mask_b, depth, config)
    edge_b = _edge_interface_contrast(mask_b, mask_a, depth, config)

    contrast_a = edge_a["mean_contrast_inside_minus_outside"] if edge_a else 0.0
    contrast_b = edge_b["mean_contrast_inside_minus_outside"] if edge_b else 0.0
    gradient_a = edge_a["mean_normal_gradient"] if edge_a else 0.0
    gradient_b = edge_b["mean_normal_gradient"] if edge_b else 0.0

    # Signed convention: positive => stroke B is higher across the interface => B later.
    junction_contrast = contrast_b - contrast_a
    junction_gradient = gradient_b - gradient_a
    gradient_supported = abs(junction_gradient) >= config.gradient_min_per_px

    mean_vote = "b_later" if mean_diff > 0 else "a_later"
    gradient_vote = "b_later" if junction_gradient > 0 else "a_later"

    score_b = (
        mean_diff / config.mean_score_scale
        + junction_contrast / config.gradient_score_scale
    )
    judged_order = "b_later" if score_b > 0 else "a_later"
    margin = abs(score_b)
    human_order = pair_spec.human_order
    correct = judged_order == human_order

    evidence = {
        "pair_id": pair_spec.pair_id,
        "sample_id": sample.sample_id,
        "stroke_a": pair_spec.stroke_a,
        "stroke_b": pair_spec.stroke_b,
        "scenario": pair_spec.scenario,
        "human_order": human_order,
        "judged_order": judged_order,
        "correct": bool(correct),
        "reversed": bool(not correct),
        "decision_score_b_positive_means_b_later": round(float(score_b), 6),
        "decision_margin": round(float(margin), 6),
        "signals": {
            "mean_depth_a": round(mean_a, 6),
            "mean_depth_b": round(mean_b, 6),
            "mean_diff_b_minus_a": round(mean_diff, 6),
            "mean_vote": mean_vote,
            "pixels_participating_a": pixels_a,
            "pixels_participating_b": pixels_b,
            "junction_overlap_pixels": overlap_pixels,
            "junction_normal_gradient": round(junction_gradient, 6),
            "junction_contrast_depth": round(junction_contrast, 6),
            "gradient_vote": gradient_vote,
            "gradient_supported_above_threshold": bool(gradient_supported),
            "gradient_threshold_per_px": config.gradient_min_per_px,
            "edge_a_interface": edge_a,
            "edge_b_interface": edge_b,
        },
        "evidence_summary": (
            f"pair {pair_spec.pair_id} ({pair_spec.stroke_a} vs {pair_spec.stroke_b}): "
            f"mean depth A={mean_a:.4f} over {pixels_a} px, B={mean_b:.4f} over {pixels_b} px "
            f"(diff B-A={mean_diff:+.4f}); junction normal gradient "
            f"{junction_gradient:+.5f} depth/px (contrast {junction_contrast:+.4f}, "
            f"edge samples A={edge_a['sample_pixels'] if edge_a else 0}, "
            f"B={edge_b['sample_pixels'] if edge_b else 0}); "
            f"judged {judged_order} vs human {human_order} -> "
            f"{'MATCH' if correct else 'REVERSED'}."
        ),
    }
    return evidence


def judge_pairs(sample: Sample, depth: np.ndarray, config: PipelineConfig) -> list[dict[str, Any]]:
    return [judge_one_pair(sample, pair, depth, config) for pair in sample.pairs]


def reversed_pairs_report(judgments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract the auditable evidence bundle for every reversed pair."""
    return [
        {
            "pair_id": item["pair_id"],
            "stroke_a": item["stroke_a"],
            "stroke_b": item["stroke_b"],
            "human_order": item["human_order"],
            "judged_order": item["judged_order"],
            "mean_depth_a": item["signals"]["mean_depth_a"],
            "mean_depth_b": item["signals"]["mean_depth_b"],
            "mean_diff_b_minus_a": item["signals"]["mean_diff_b_minus_a"],
            "junction_normal_gradient": item["signals"]["junction_normal_gradient"],
            "junction_contrast_depth": item["signals"]["junction_contrast_depth"],
            "pixels_participating_a": item["signals"]["pixels_participating_a"],
            "pixels_participating_b": item["signals"]["pixels_participating_b"],
            "gradient_edge_samples_a": (item["signals"]["edge_a_interface"] or {}).get("sample_pixels", 0),
            "gradient_edge_samples_b": (item["signals"]["edge_b_interface"] or {}).get("sample_pixels", 0),
            "evidence_summary": item["evidence_summary"],
        }
        for item in judgments if item["reversed"]
    ]
