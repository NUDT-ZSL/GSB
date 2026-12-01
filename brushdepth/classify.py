"""Connected-hole classification and local edge-orientation estimation.

Every connected component of the void mask is classified as either
``background_side`` (code 1) or ``intra_stroke`` (code 2) using three
independent evidences:

* distance of component pixels to each stroke skeleton (ratio to half width);
* fraction of component / surrounding ring covered by stroke bitmaps;
* observed depth of the surrounding ring (background-like vs stroke-like).

A hole that hugs a stroke edge but sits outside the bitmap and shows
background-like adjacent depth is always reported as background side, never
as an intra-stroke hole.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import PipelineConfig
from .geometry import (
    PolylineDistance,
    angular_distance_deg,
    binary_dilation,
    connected_components,
    grid_coordinates,
    polyline_distance_field,
    sobel_gradients,
)
from .schema import Sample

LABEL_NOT_HOLE = 0
LABEL_BACKGROUND = 1
LABEL_INTRA = 2

KIND_BACKGROUND = "background_side"
KIND_INTRA = "intra_stroke"


@dataclass
class HoleClassification:
    hole_index: int
    hole_id: str
    label_code: int
    kind: str
    owner_stroke: str | None
    nearest_stroke: str | None
    area: int
    bbox: list[int]
    centroid_xy: list[float]
    metrics: dict[str, Any]
    decision_trace: list[dict[str, Any]]
    rationale: str
    orientation: dict[str, Any] = field(default_factory=dict)
    candidate_scores: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hole_id": self.hole_id,
            "hole_index": self.hole_index,
            "label_code": self.label_code,
            "kind": self.kind,
            "owner_stroke": self.owner_stroke,
            "nearest_stroke": self.nearest_stroke,
            "area_pixels": self.area,
            "bbox_y0x0y1x1": self.bbox,
            "centroid_xy": self.centroid_xy,
            "metrics": self.metrics,
            "decision_trace": self.decision_trace,
            "orientation": self.orientation,
            "candidate_scores": self.candidate_scores,
            "rationale": self.rationale,
        }


def compute_distance_info(sample: Sample) -> dict[str, PolylineDistance]:
    xs, ys = grid_coordinates(sample.height, sample.width)
    return {
        spec.stroke_id: polyline_distance_field(xs, ys, spec.polyline)
        for spec in sample.strokes
    }


def _circular_line_angle(angles_weighted: list[tuple[float, float]]) -> tuple[float, float]:
    """Weighted circular mean of unoriented line angles; returns (angle_deg, coherence)."""
    sin2 = 0.0
    cos2 = 0.0
    weight_sum = 0.0
    for angle_deg, weight in angles_weighted:
        rad = np.deg2rad(2.0 * angle_deg)
        sin2 += weight * np.sin(rad)
        cos2 += weight * np.cos(rad)
        weight_sum += weight
    if weight_sum <= 0:
        return 0.0, 0.0
    angle = float(0.5 * np.degrees(np.arctan2(sin2, cos2)) % 180.0)
    coherence = float(np.hypot(sin2, cos2) / weight_sum)
    return angle, coherence


def estimate_orientation(
    sample: Sample,
    comp: np.ndarray,
    owner_index: int | None,
    dist_info: dict[str, PolylineDistance],
    config: PipelineConfig,
) -> dict[str, Any]:
    """Local stroke-flow orientation for the diffusion kernel axis.

    Combines the owner skeleton tangent (geometry) with Sobel edge-direction
    votes collected in the ring around the hole (requirement 4).
    """
    skeleton_angle = None
    if owner_index is not None:
        sid = sample.strokes[owner_index].stroke_id
        info = dist_info[sid]
        tx = float(np.mean(info.tangent_x[comp]))
        ty = float(np.mean(info.tangent_y[comp]))
        skeleton_angle = float(np.degrees(np.arctan2(ty, tx)) % 180.0)

    edge_angle = None
    edge_coherence = 0.0
    edge_votes = 0
    if owner_index is not None:
        mask = sample.stroke_masks[owner_index].astype(np.float64)
        gx, gy = sobel_gradients(mask)
        magnitude = np.hypot(gx, gy)
        ring = binary_dilation(comp, config.ring_radius) & ~comp
        vote_mask = ring & (magnitude > 0.15)
        edge_votes = int(vote_mask.sum())
        if edge_votes >= 5:
            weights = magnitude[vote_mask] ** 2
            # Edge tangent is the gradient rotated by 90 degrees in xy coords.
            tangent_x = -gy[vote_mask]
            tangent_y = gx[vote_mask]
            angles = np.degrees(np.arctan2(tangent_y, tangent_x)) % 180.0
            weighted = [(float(a), float(w)) for a, w in zip(angles, weights)]
            edge_angle, edge_coherence = _circular_line_angle(weighted)

    alignment = None
    if skeleton_angle is not None and edge_angle is not None:
        alignment = round(angular_distance_deg(skeleton_angle, edge_angle), 2)

    use_edge = edge_angle is not None and edge_votes >= 8 and edge_coherence >= 0.25
    if use_edge:
        theta = edge_angle
        source = "local_edge_direction"
    elif skeleton_angle is not None:
        theta = skeleton_angle
        source = "skeleton_tangent"
    else:
        theta = 0.0
        source = "isotropic_fallback"

    return {
        "kernel_axis_deg": round(theta, 3),
        "orientation_source": source,
        "skeleton_tangent_deg": None if skeleton_angle is None else round(skeleton_angle, 3),
        "edge_direction_deg": None if edge_angle is None else round(edge_angle, 3),
        "edge_coherence": round(edge_coherence, 3),
        "edge_votes": edge_votes,
        "edge_skeleton_misalignment_deg": alignment,
        "anisotropy_ratio": config.anisotropy_ratio,
    }


def classify_holes(
    sample: Sample,
    config: PipelineConfig,
    dist_info: dict[str, PolylineDistance] | None = None,
) -> tuple[list[HoleClassification], np.ndarray, np.ndarray, int]:
    """Classify every connected hole component.

    Returns ``(classifications, label_mask_int8, component_map_int32, count)``.
    """
    if dist_info is None:
        dist_info = compute_distance_info(sample)

    hole_bool = sample.hole_mask.astype(bool)
    component_map, count = connected_components(hole_bool, connectivity=4)
    cover = sample.cover_mask.astype(bool)
    scan = sample.scan_depth
    finite_scan = np.isfinite(scan)

    label_mask = np.zeros((sample.height, sample.width), dtype=np.int8)
    results: list[HoleClassification] = []

    for hole_index in range(1, count + 1):
        comp = component_map == hole_index
        ys, xs = np.nonzero(comp)
        centroid_x = float(xs.mean())
        centroid_y = float(ys.mean())
        hole_id = f"H{hole_index:02d}"

        ring = binary_dilation(comp, config.ring_radius) & ~comp
        ring_obs = ring & finite_scan
        adj_depth = float(np.median(scan[ring_obs])) if ring_obs.any() else float(
            sample.background_depth)

        candidate_scores: list[dict[str, Any]] = []
        for k, spec in enumerate(sample.strokes):
            info = dist_info[spec.stroke_id]
            distance = info.distance
            mask = sample.stroke_masks[k].astype(bool)
            inside = int((comp & mask).sum())
            ring_cov = float((ring & mask).sum() / max(int(ring.sum()), 1))
            ring_stroke_obs = ring & mask & finite_scan
            ring_depth = float(np.median(scan[ring_stroke_obs])) if ring_stroke_obs.any() else None
            score = {
                "stroke_id": spec.stroke_id,
                "half_width": spec.half_width,
                "median_skeleton_distance": round(float(np.median(distance[comp])), 3),
                "min_skeleton_distance": round(float(distance[comp].min()), 3),
                "median_distance_ratio": round(float(np.median(distance[comp]) / spec.half_width), 3),
                "component_pixels_inside_bitmap": inside,
                "inside_fraction": round(inside / int(comp.sum()), 4),
                "ring_coverage": round(ring_cov, 4),
                "ring_observed_depth_median": None if ring_depth is None else round(ring_depth, 4),
            }
            candidate_scores.append(score)

        ring_bg_obs = ring & ~cover & finite_scan
        ring_bg_depth = float(np.median(scan[ring_bg_obs])) if ring_bg_obs.any() else None
        union_ring_coverage = float((ring & cover).sum() / max(int(ring.sum()), 1))

        def best_key(score: dict[str, Any]) -> tuple[int, float]:
            return (score["component_pixels_inside_bitmap"],
                    -score["median_skeleton_distance"])

        geometric = max(candidate_scores, key=best_key)
        owner_sid: str | None = geometric["stroke_id"] if geometric[
            "component_pixels_inside_bitmap"] > 0 else None
        nearest = min(candidate_scores, key=lambda s: s["min_skeleton_distance"])["stroke_id"]

        owner_score = geometric if owner_sid is not None else min(
            candidate_scores, key=lambda s: s["median_distance_ratio"])
        owner_ratio = float(owner_score["median_distance_ratio"])
        owner_inside = float(owner_score["inside_fraction"])
        owner_ring_cov = float(owner_score["ring_coverage"])

        p_inside = owner_inside >= config.intra_inside_frac
        p_distance = owner_ratio <= config.intra_dmed_ratio
        p_ring = owner_ring_cov >= config.intra_ring_coverage
        geometry_intra = bool(p_inside and p_distance and p_ring)
        depth_bg_like = adj_depth <= sample.background_depth + config.background_like_depth
        edge_hug_background = (
            owner_ratio > 0.9 or owner_inside < config.intra_inside_frac) and depth_bg_like

        is_intra = geometry_intra and not edge_hug_background
        label_code = LABEL_INTRA if is_intra else LABEL_BACKGROUND
        kind = KIND_INTRA if is_intra else KIND_BACKGROUND
        if not is_intra:
            owner_sid_for_diffusion = None
        else:
            owner_sid_for_diffusion = owner_sid

        owner_index = None
        if owner_sid_for_diffusion is not None:
            owner_index = next(i for i, s in enumerate(sample.strokes)
                              if s.stroke_id == owner_sid_for_diffusion)
        orientation = estimate_orientation(
            sample, comp, owner_index, dist_info, config)

        trace = [
            {"rule": "component_area", "passed": True,
             "detail": f"connected component has {int(comp.sum())} pixels (4-connectivity)"},
            {"rule": "inside_bitmap_fraction",
             "passed": p_inside if owner_sid is not None else False,
             "detail": f"owner {owner_sid} inside_fraction={owner_inside:.3f} "
                       f"(threshold {config.intra_inside_frac})"},
            {"rule": "skeleton_distance_ratio", "passed": p_distance,
             "detail": f"median dist/half_width={owner_ratio:.3f} "
                       f"(intra <= {config.intra_dmed_ratio}); "
                       f"min distance={owner_score['min_skeleton_distance']:.2f}px"},
            {"rule": "surrounding_stroke_coverage", "passed": p_ring,
             "detail": f"ring(r={config.ring_radius}) coverage by {owner_sid}="
                       f"{owner_ring_cov:.3f} (threshold {config.intra_ring_coverage}); "
                       f"union coverage={union_ring_coverage:.3f}"},
            {"rule": "adjacent_depth_background_evidence", "passed": depth_bg_like,
             "detail": f"ring observed depth median={adj_depth:.4f}, "
                       f"background={sample.background_depth:.2f}, "
                       f"bg-ring median={None if ring_bg_depth is None else round(ring_bg_depth, 4)}"},
            {"rule": "edge_hug_guard", "passed": not edge_hug_background,
             "detail": "hugging-edge + background-like depth guard "
                       f"{'triggered -> background_side' if edge_hug_background else 'not triggered'}"},
        ]

        if is_intra:
            rationale = (
                f"{hole_id}: 笔画内空洞（归属 {owner_sid}）。组件 {int(comp.sum())}px 全部/大部位于 "
                f"{owner_sid} 位图内（inside={owner_inside:.2f}），到骨架中位距离仅 "
                f"{owner_ratio:.2f} 倍半宽，周边笔画覆盖率 {owner_ring_cov:.2f}，"
                f"邻域深度中位 {adj_depth:.3f} 为笔画深度而非背景；核方向取 "
                f"{orientation['kernel_axis_deg']:.1f}°（{orientation['orientation_source']}）。")
        else:
            rationale = (
                f"{hole_id}: 背景侧空洞。组件不在任何笔画位图内（最近候选 {nearest} 的 "
                f"inside_fraction={owner_inside:.2f}，中位骨架距离比 {owner_ratio:.2f} > "
                f"{config.intra_dmed_ratio}），周边覆盖率 {owner_ring_cov:.2f}，"
                f"邻域深度中位 {adj_depth:.4f} 接近背景 {sample.background_depth:.2f}；"
                f"{'紧贴笔画边缘但按约束不得作为笔画内空洞' if owner_ratio > 0.9 else '位于开放背景'}。"
                f"扩散仅使用背景源，禁止笔画深度渗入。")

        classification = HoleClassification(
            hole_index=hole_index,
            hole_id=hole_id,
            label_code=label_code,
            kind=kind,
            owner_stroke=owner_sid_for_diffusion,
            nearest_stroke=nearest,
            area=int(comp.sum()),
            bbox=[int(ys.min()), int(xs.min()), int(ys.max()), int(xs.max())],
            centroid_xy=[round(centroid_x, 2), round(centroid_y, 2)],
            metrics={
                "ring_size": int(ring.sum()),
                "union_ring_coverage": round(union_ring_coverage, 4),
                "adjacent_observed_depth_median": round(adj_depth, 6),
                "ring_background_depth_median": None if ring_bg_depth is None
                else round(ring_bg_depth, 6),
            },
            decision_trace=trace,
            rationale=rationale,
            orientation=orientation,
            candidate_scores=candidate_scores,
        )
        results.append(classification)
        label_mask[comp] = label_code

    return results, label_mask, component_map, count
