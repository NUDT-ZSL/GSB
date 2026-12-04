"""Ring-based deformation metrics for the elbow twist sample."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

import numpy as np

from .model import Ring


@dataclass
class RingMetric:
    ring_index: int
    axis_position: float
    segment: str
    vertex_indices: list[int]
    bind_area: float
    deformed_area: float
    area_ratio: float
    bind_perimeter: float
    deformed_perimeter: float
    perimeter_ratio: float
    bind_length: float
    deformed_length: float
    length_ratio: float
    bind_volume: float
    deformed_volume: float
    volume_ratio: float

    def to_dict(self) -> dict[str, object]:
        return {
            "ring_index": self.ring_index,
            "axis_position": float(self.axis_position),
            "segment": self.segment,
            "vertex_indices": list(self.vertex_indices),
            "bind_area": float(self.bind_area),
            "deformed_area": float(self.deformed_area),
            "area_ratio": float(self.area_ratio),
            "bind_perimeter": float(self.bind_perimeter),
            "deformed_perimeter": float(self.deformed_perimeter),
            "perimeter_ratio": float(self.perimeter_ratio),
            "bind_length": float(self.bind_length),
            "deformed_length": float(self.deformed_length),
            "length_ratio": float(self.length_ratio),
            "bind_volume": float(self.bind_volume),
            "deformed_volume": float(self.deformed_volume),
            "volume_ratio": float(self.volume_ratio),
        }


@dataclass
class RingRatioSet:
    rings: list[RingMetric]
    vertex_area_ratio: np.ndarray
    vertex_perimeter_ratio: np.ndarray
    vertex_volume_ratio: np.ndarray


@dataclass
class CollapseMetrics:
    threshold: float
    twist_angle_deg: float
    twist_active: bool
    twist_region_mask: np.ndarray
    collapse_mask: np.ndarray
    collapse_score: np.ndarray
    volume_ratio: np.ndarray
    perimeter_ratio: np.ndarray
    area_ratio: np.ndarray
    ring_metrics: list[RingMetric]
    collapsed_vertices: list[int] = field(default_factory=list)
    max_collapse_ratio: float = 0.0
    max_twist_region_collapse_ratio: float = 0.0
    min_volume_ratio: float = 1.0
    min_perimeter_ratio: float = 1.0


@dataclass
class DQSComparison:
    position_deviation: np.ndarray
    volume_improvement: np.ndarray
    perimeter_improvement: np.ndarray
    improvement_label: list[str]
    collapse_vertices: list[int]
    positive_count: int
    negative_count: int
    zero_count: int
    mean_position_deviation: float
    max_position_deviation: float
    mean_volume_improvement: float
    max_volume_improvement: float
    min_volume_improvement: float
    dqs_min_volume_ratio: float
    dqs_min_perimeter_ratio: float
    lbs_outside_bbox: np.ndarray
    dqs_outside_bbox: np.ndarray
    new_outside_bbox: np.ndarray
    new_outside_count: int


def _ring_area_perimeter(points: np.ndarray) -> tuple[float, float]:
    p = np.asarray(points, dtype=float)
    center = np.mean(p, axis=0)
    area = 0.0
    perimeter = 0.0
    n = p.shape[0]
    for i in range(n):
        a = p[i] - center
        b = p[(i + 1) % n] - center
        area += 0.5 * float(np.linalg.norm(np.cross(a, b)))
        perimeter += float(np.linalg.norm(p[(i + 1) % n] - p[i]))
    return area, perimeter


def _ring_lengths(centers: np.ndarray) -> np.ndarray:
    n = centers.shape[0]
    lengths = np.zeros(n, dtype=float)
    if n == 1:
        return np.ones(1, dtype=float)
    for i in range(n):
        if i == 0:
            lengths[i] = float(np.linalg.norm(centers[1] - centers[0]))
        elif i == n - 1:
            lengths[i] = float(np.linalg.norm(centers[-1] - centers[-2]))
        else:
            lengths[i] = 0.5 * (
                float(np.linalg.norm(centers[i] - centers[i - 1]))
                + float(np.linalg.norm(centers[i + 1] - centers[i]))
            )
    return lengths


def compute_ring_ratios(
    deformed_positions: np.ndarray,
    bind_positions: np.ndarray,
    rings: Sequence[Ring],
) -> RingRatioSet:
    """Compare ring cross-sections and local slice volumes with bind pose."""
    deformed = np.asarray(deformed_positions, dtype=float)
    bind = np.asarray(bind_positions, dtype=float)
    count = int(bind.shape[0])
    vertex_area = np.ones(count, dtype=float)
    vertex_perimeter = np.ones(count, dtype=float)
    vertex_volume = np.ones(count, dtype=float)

    bind_centers = np.stack(
        [np.mean(bind[np.asarray(ring.vertex_indices, dtype=int)], axis=0) for ring in rings],
        axis=0,
    )
    def_centers = np.stack(
        [np.mean(deformed[np.asarray(ring.vertex_indices, dtype=int)], axis=0) for ring in rings],
        axis=0,
    )
    bind_lengths = _ring_lengths(bind_centers)
    def_lengths = _ring_lengths(def_centers)

    ring_metrics: list[RingMetric] = []
    for ring, bind_len, def_len in zip(rings, bind_lengths, def_lengths):
        idx = np.asarray(ring.vertex_indices, dtype=int)
        bind_area, bind_perim = _ring_area_perimeter(bind[idx])
        def_area, def_perim = _ring_area_perimeter(deformed[idx])
        area_ratio = def_area / bind_area if bind_area > 1e-12 else 1.0
        perim_ratio = def_perim / bind_perim if bind_perim > 1e-12 else 1.0
        bind_volume = bind_area * float(bind_len)
        def_volume = def_area * float(def_len)
        volume_ratio = def_volume / bind_volume if bind_volume > 1e-12 else 1.0
        metric = RingMetric(
            ring_index=int(ring.index),
            axis_position=float(ring.axis_position),
            segment=ring.segment,
            vertex_indices=[int(i) for i in idx],
            bind_area=float(bind_area),
            deformed_area=float(def_area),
            area_ratio=float(area_ratio),
            bind_perimeter=float(bind_perim),
            deformed_perimeter=float(def_perim),
            perimeter_ratio=float(perim_ratio),
            bind_length=float(bind_len),
            deformed_length=float(def_len),
            length_ratio=float(def_len / bind_len) if bind_len > 1e-12 else 1.0,
            bind_volume=float(bind_volume),
            deformed_volume=float(def_volume),
            volume_ratio=float(volume_ratio),
        )
        ring_metrics.append(metric)
        vertex_area[idx] = area_ratio
        vertex_perimeter[idx] = perim_ratio
        vertex_volume[idx] = volume_ratio

    return RingRatioSet(
        rings=ring_metrics,
        vertex_area_ratio=vertex_area,
        vertex_perimeter_ratio=vertex_perimeter,
        vertex_volume_ratio=vertex_volume,
    )


def twist_region_mask(
    normalized_weights: Sequence[Sequence[tuple[str, float]]],
    pair: tuple[str, str],
    eligible: np.ndarray,
    min_weight: float = 0.01,
) -> np.ndarray:
    a, b = pair
    mask = np.zeros(len(normalized_weights), dtype=bool)
    for i, influences in enumerate(normalized_weights):
        if not bool(eligible[i]):
            continue
        wa = sum(w for bone, w in influences if bone == a)
        wb = sum(w for bone, w in influences if bone == b)
        mask[i] = wa > min_weight and wb > min_weight
    return mask


def classify_collapse(
    ratios: RingRatioSet,
    region_mask: np.ndarray,
    threshold: float,
    twist_angle_deg: float,
    min_twist_angle_deg: float = 30.0,
) -> CollapseMetrics:
    count = int(region_mask.shape[0])
    volume_ratio = ratios.vertex_volume_ratio.copy()
    perimeter_ratio = ratios.vertex_perimeter_ratio.copy()
    area_ratio = ratios.vertex_area_ratio.copy()
    twist_active = abs(float(twist_angle_deg)) > float(min_twist_angle_deg)
    collapse = np.zeros(count, dtype=bool)
    score = np.zeros(count, dtype=float)

    if twist_active:
        candidate = np.asarray(region_mask, dtype=bool)
        collapse[candidate] = (volume_ratio[candidate] < threshold) | (
            perimeter_ratio[candidate] < threshold
        )
        score[candidate] = np.maximum(
            1.0 - volume_ratio[candidate], 1.0 - perimeter_ratio[candidate]
        )

    collapse_indices = [int(i) for i in np.flatnonzero(collapse)]
    active_indices = np.flatnonzero(np.asarray(region_mask, dtype=bool) & twist_active)
    if active_indices.size:
        min_volume = float(np.min(volume_ratio[active_indices]))
        min_perimeter = float(np.min(perimeter_ratio[active_indices]))
        max_region_ratio = float(np.max(score[active_indices]))
    else:
        min_volume = 1.0
        min_perimeter = 1.0
        max_region_ratio = 0.0
    max_collapsed_ratio = float(np.max(score[collapse])) if collapse_indices else 0.0

    return CollapseMetrics(
        threshold=float(threshold),
        twist_angle_deg=float(twist_angle_deg),
        twist_active=bool(twist_active),
        twist_region_mask=np.asarray(region_mask, dtype=bool).copy(),
        collapse_mask=collapse,
        collapse_score=score,
        volume_ratio=volume_ratio,
        perimeter_ratio=perimeter_ratio,
        area_ratio=area_ratio,
        ring_metrics=ratios.rings,
        collapsed_vertices=collapse_indices,
        max_collapse_ratio=max_collapsed_ratio,
        max_twist_region_collapse_ratio=max_region_ratio,
        min_volume_ratio=min_volume,
        min_perimeter_ratio=min_perimeter,
    )


def compute_collapse_metrics(
    deformed_positions: np.ndarray,
    bind_positions: np.ndarray,
    rings: Sequence[Ring],
    normalized_weights: Sequence[Sequence[tuple[str, float]]],
    pair: tuple[str, str],
    eligible: np.ndarray,
    twist_angle_deg: float,
    threshold: float,
    min_twist_angle_deg: float = 30.0,
) -> CollapseMetrics:
    ratios = compute_ring_ratios(deformed_positions, bind_positions, rings)
    region = twist_region_mask(normalized_weights, pair, eligible)
    return classify_collapse(ratios, region, threshold, twist_angle_deg, min_twist_angle_deg)


def compare_with_dqs(
    lbs_positions: np.ndarray,
    dqs_positions: np.ndarray,
    lbs_metrics: CollapseMetrics,
    dqs_ratios: RingRatioSet,
    bind_positions: np.ndarray,
    bbox_tolerance: float = 1e-9,
) -> DQSComparison:
    lbs = np.asarray(lbs_positions, dtype=float)
    dqs = np.asarray(dqs_positions, dtype=float)
    bind = np.asarray(bind_positions, dtype=float)
    deviation = np.linalg.norm(dqs - lbs, axis=1)
    collapse = np.asarray(lbs_metrics.collapse_mask, dtype=bool)
    volume_improvement = dqs_ratios.vertex_volume_ratio - lbs_metrics.volume_ratio
    perimeter_improvement = dqs_ratios.vertex_perimeter_ratio - lbs_metrics.perimeter_ratio

    labels: list[str] = []
    for i in np.flatnonzero(collapse):
        delta = float(volume_improvement[int(i)])
        if delta > 1e-9:
            labels.append("positive")
        elif delta < -1e-9:
            labels.append("negative")
        else:
            labels.append("zero")

    bbox_min = np.min(bind, axis=0) - bbox_tolerance
    bbox_max = np.max(bind, axis=0) + bbox_tolerance
    lbs_outside = np.any((lbs < bbox_min) | (lbs > bbox_max), axis=1)
    dqs_outside = np.any((dqs < bbox_min) | (dqs > bbox_max), axis=1)
    new_outside = dqs_outside & ~lbs_outside

    collapse_indices = [int(i) for i in np.flatnonzero(collapse)]
    if collapse_indices:
        improvement_values = volume_improvement[np.asarray(collapse_indices, dtype=int)]
        deviation_values = deviation[np.asarray(collapse_indices, dtype=int)]
        mean_improvement = float(np.mean(improvement_values))
        max_improvement = float(np.max(improvement_values))
        min_improvement = float(np.min(improvement_values))
        mean_deviation = float(np.mean(deviation_values))
        max_deviation = float(np.max(deviation_values))
        dqs_min_volume = float(np.min(dqs_ratios.vertex_volume_ratio[np.asarray(collapse_indices)]))
        dqs_min_perimeter = float(
            np.min(dqs_ratios.vertex_perimeter_ratio[np.asarray(collapse_indices)])
        )
    else:
        mean_improvement = max_improvement = min_improvement = 0.0
        mean_deviation = max_deviation = 0.0
        dqs_min_volume = 1.0
        dqs_min_perimeter = 1.0

    return DQSComparison(
        position_deviation=deviation,
        volume_improvement=volume_improvement,
        perimeter_improvement=perimeter_improvement,
        improvement_label=labels,
        collapse_vertices=collapse_indices,
        positive_count=labels.count("positive"),
        negative_count=labels.count("negative"),
        zero_count=labels.count("zero"),
        mean_position_deviation=mean_deviation,
        max_position_deviation=max_deviation,
        mean_volume_improvement=mean_improvement,
        max_volume_improvement=max_improvement,
        min_volume_improvement=min_improvement,
        dqs_min_volume_ratio=dqs_min_volume,
        dqs_min_perimeter_ratio=dqs_min_perimeter,
        lbs_outside_bbox=lbs_outside,
        dqs_outside_bbox=dqs_outside,
        new_outside_bbox=new_outside,
        new_outside_count=int(np.count_nonzero(new_outside)),
    )

