"""3D distance-based individual separation and overlap detection."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Individual:
    individual_id: int
    point_ids: list
    position_mm: np.ndarray
    body_length_mm: float
    extent_axes_mm: list
    num_points: int


@dataclass
class OverlapEvent:
    individual_a: int
    individual_b: int
    distance_mm: float
    threshold_mm: float
    basis: str


@dataclass
class SegmentationResult:
    individuals: list
    overlap_events: list
    isolated_noise_point_ids: list


def _dbscan(points: np.ndarray, eps: float, min_points: int) -> np.ndarray:
    n = points.shape[0]
    labels = np.full(n, -1, dtype=int)
    visited = np.zeros(n, dtype=bool)
    cluster_id = 0
    for seed in range(n):
        if visited[seed]:
            continue
        visited[seed] = True
        neighbours = np.where(np.linalg.norm(points - points[seed], axis=1) <= eps)[0]
        if neighbours.size < min_points:
            labels[seed] = -1
            continue
        labels[seed] = cluster_id
        queue = list(neighbours)
        head = 0
        while head < len(queue):
            candidate = queue[head]
            head += 1
            if not visited[candidate]:
                visited[candidate] = True
                cand_neighbours = np.where(
                    np.linalg.norm(points - points[candidate], axis=1) <= eps
                )[0]
                if cand_neighbours.size >= min_points:
                    for nb in cand_neighbours:
                        if nb not in queue:
                            queue.append(int(nb))
            if labels[candidate] == -1:
                labels[candidate] = cluster_id
        cluster_id += 1
    return labels


def segment_individuals(points_mm: np.ndarray, point_ids: list, cfg: dict) -> SegmentationResult:
    eps = cfg["cluster_eps_mm"]
    min_points = cfg["min_cluster_points"]
    overlap_threshold = cfg["overlap_distance_mm"]
    labels = _dbscan(np.asarray(points_mm, dtype=np.float64), eps, min_points)

    individuals = []
    for cluster_id in sorted(set(labels[labels >= 0])):
        member_idx = np.where(labels == cluster_id)[0]
        cluster_pts = points_mm[member_idx]
        centroid = cluster_pts.mean(axis=0)
        # Body length = maximum pairwise 3D distance inside the individual.
        diffs = cluster_pts[:, None, :] - cluster_pts[None, :, :]
        pair_distances = np.linalg.norm(diffs, axis=2)
        body_length = float(pair_distances.max())
        extent = [float(v) for v in (cluster_pts.max(axis=0) - cluster_pts.min(axis=0))]
        individuals.append(
            Individual(
                individual_id=cluster_id,
                point_ids=[int(point_ids[i]) for i in member_idx],
                position_mm=centroid,
                body_length_mm=body_length,
                extent_axes_mm=extent,
                num_points=int(member_idx.size),
            )
        )

    # Overlap declaration and separation are handled by the dedicated
    # overlap_split module, which distinguishes touching bodies from fragments.
    overlap_events = []

    noise_ids = [int(point_ids[i]) for i in np.where(labels == -1)[0]]
    return SegmentationResult(
        individuals=individuals,
        overlap_events=overlap_events,
        isolated_noise_point_ids=noise_ids,
    )
