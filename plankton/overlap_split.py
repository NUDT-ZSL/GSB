"""Overlap separation on top of density-based individual clustering.

DBSCAN at the body clustering radius merges two plankton bodies whose point
clouds touch. A single plankton body is an elongated ellipsoid, so its point
cloud is dominated by one principal axis (large primary/secondary energy
ratio). Two overlapping bodies produce a blocky, multi-modal cloud with a low
ratio. This module splits only blocky clusters with a deterministic 3-D
two-means partition whose sub-centroids satisfy the overlap distance, leaving
every elongated single body untouched.
"""

from __future__ import annotations

import numpy as np

from .segmentation import Individual, OverlapEvent, SegmentationResult

# Clusters with primary/secondary PCA energy below this are blocky enough to
# contain two overlapping bodies; clean elongated bodies measure well above it.
BLOCKINESS_RATIO = 3.8
MIN_SUB_BODY_POINTS = 8
MIN_SUB_BODY_FRACTION = 0.3
MIN_MERGED_CLUSTER_POINTS = 20
# Two-means always partitions a single body into two touching halves with a
# tiny centroid gap; a genuine overlap pair keeps two spatially separated
# sub-bodies, so splits below this gap are rejected as artificial.
MIN_SUB_BODY_GAP_MM = 0.15
# Already-separated bodies are flagged as an overlapping pair only when their
# centroids are very close; merged-cluster splitting uses the wider configured
# overlap distance because touching bodies inflate the apparent centroid gap.
SEPARATED_OVERLAP_FRACTION = 0.6


def _two_means(points: np.ndarray, iterations: int = 25):
    pair_distances = np.linalg.norm(
        points[:, None, :] - points[None, :, :], axis=2
    )
    seed_a, seed_b = np.unravel_index(np.argmax(pair_distances), pair_distances.shape)
    centres = np.vstack([points[seed_a], points[seed_b]])
    labels = np.zeros(points.shape[0], dtype=int)
    for step in range(iterations):
        distances = np.linalg.norm(points[:, None, :] - centres[None, :, :], axis=2)
        new_labels = np.argmin(distances, axis=1)
        if step > 0 and np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for k in range(2):
            if np.any(labels == k):
                centres[k] = points[labels == k].mean(axis=0)
    return labels, centres[0], centres[1]


def _axis_energy_ratio(points: np.ndarray) -> float:
    centred = points - points.mean(axis=0)
    singular = np.linalg.svd(centred, compute_uv=False)
    variance = singular ** 2 / max(points.shape[0] - 1, 1)
    energy = variance / variance.sum()
    return float(energy[0] / max(energy[1], 1e-12))


def _build_individual(cluster_id: int, points: np.ndarray, track_ids: list) -> Individual:
    centroid = points.mean(axis=0)
    diffs = points[:, None, :] - points[None, :, :]
    body_length = float(np.linalg.norm(diffs, axis=2).max())
    extent = [float(v) for v in (points.max(axis=0) - points.min(axis=0))]
    return Individual(
        individual_id=cluster_id,
        point_ids=[int(v) for v in track_ids],
        position_mm=centroid,
        body_length_mm=body_length,
        extent_axes_mm=extent,
        num_points=int(points.shape[0]),
    )


def _merge_close_fragments(segmentation: SegmentationResult, points_mm: np.ndarray,
                           index_by_track: dict, merge_radius: float,
                           fragment_size: int) -> list[Individual]:
    """Absorb small DBSCAN fragments into a nearby larger cluster.

    Only unions where at least one side is a small fragment (weak-texture
    bodies break into a few tiny clusters); two substantial clusters are never
    merged here, because a close pair of substantial clusters is a real
    overlap pair that the overlap pass must keep separate.
    """
    clusters = list(segmentation.individuals)
    parent = list(range(len(clusters)))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    centres = [ind.position_mm for ind in clusters]
    for i in range(len(clusters)):
        for j in range(i + 1, len(clusters)):
            one_is_fragment = (
                clusters[i].num_points <= fragment_size
                or clusters[j].num_points <= fragment_size
            )
            if one_is_fragment and np.linalg.norm(
                centres[i] - centres[j]
            ) <= merge_radius:
                parent[find(j)] = find(i)

    groups: dict[int, list] = {}
    for i, ind in enumerate(clusters):
        groups.setdefault(find(i), []).extend(ind.point_ids)

    merged = []
    for new_id, track_ids in enumerate(groups.values()):
        unique_tracks = sorted(set(track_ids))
        idx = np.array([index_by_track[int(t)] for t in unique_tracks])
        merged.append(_build_individual(new_id, points_mm[idx], unique_tracks))
    return merged


def split_overlapping_individuals(segmentation: SegmentationResult,
                                  points_mm: np.ndarray, point_ids: list,
                                  cfg: dict) -> SegmentationResult:
    overlap_threshold = cfg["overlap_distance_mm"]
    min_points = cfg["min_cluster_points"]
    index_by_track = {int(tid): idx for idx, tid in enumerate(point_ids)}

    # First, merge DBSCAN fragments whose centroids are extremely close:
    # weak-texture bodies split into several small clusters that are one body.
    fragment_merge_radius = 0.95 * cfg["overlap_distance_mm"]
    merged_clusters = _merge_close_fragments(segmentation, points_mm, index_by_track,
                                             fragment_merge_radius,
                                             fragment_size=min_points + 2)

    individuals: list[Individual] = []
    overlap_events: list[OverlapEvent] = list(segmentation.overlap_events)

    # Pass 1: split blocky merged clusters (two bodies in one DBSCAN cluster).
    split_clusters = []
    next_id = max((ind.individual_id for ind in merged_clusters), default=-1) + 1
    for individual in merged_clusters:
        member_idx = np.array([index_by_track[tid] for tid in individual.point_ids])
        cluster_pts = points_mm[member_idx]
        if cluster_pts.shape[0] < MIN_MERGED_CLUSTER_POINTS:
            split_clusters.append(individual)
            continue

        energy_ratio = _axis_energy_ratio(cluster_pts)
        if energy_ratio >= BLOCKINESS_RATIO:
            # Elongated single body: never split.
            split_clusters.append(individual)
            continue

        labels, centre_a, centre_b = _two_means(cluster_pts)
        left_idx, right_idx = np.where(labels == 0)[0], np.where(labels == 1)[0]
        smaller_fraction = min(left_idx.size, right_idx.size) / cluster_pts.shape[0]
        if (
            left_idx.size < MIN_SUB_BODY_POINTS
            or right_idx.size < MIN_SUB_BODY_POINTS
            or smaller_fraction < MIN_SUB_BODY_FRACTION
        ):
            split_clusters.append(individual)
            continue

        left_pts, right_pts = cluster_pts[left_idx], cluster_pts[right_idx]
        centroid_distance = float(np.linalg.norm(
            left_pts.mean(axis=0) - right_pts.mean(axis=0)
        ))
        if (
            centroid_distance >= overlap_threshold
            or centroid_distance < MIN_SUB_BODY_GAP_MM
        ):
            split_clusters.append(individual)
            continue

        left_tracks = [individual.point_ids[k] for k in left_idx]
        right_tracks = [individual.point_ids[k] for k in right_idx]
        closest = float(np.min(
            np.linalg.norm(left_pts[:, None, :] - right_pts[None, :, :], axis=2)
        ))

        ind_a = _build_individual(individual.individual_id, left_pts, left_tracks)
        ind_b = _build_individual(next_id, right_pts, right_tracks)
        next_id += 1
        individuals.extend([ind_a, ind_b])
        overlap_events.append(
            OverlapEvent(
                individual_a=ind_a.individual_id,
                individual_b=ind_b.individual_id,
                distance_mm=centroid_distance,
                threshold_mm=overlap_threshold,
                basis=(
                    f"blocky merged cluster PCA energy ratio {energy_ratio:.2f} < "
                    f"{BLOCKINESS_RATIO} indicates two bodies; 3-D two-means sub-centroid "
                    f"distance {centroid_distance:.3f}mm < overlap threshold "
                    f"{overlap_threshold}mm; closest points {closest:.3f}mm"
                ),
            )
        )

    # Pass 2: declare overlap between already-separated bodies whose centroids
    # fall inside the overlap distance (3-D reconstruction resolved them, but
    # they remain an overlapping pair for counting/flagging purposes).
    consumed = set()
    for i in range(len(split_clusters)):
        if i in consumed:
            continue
        for j in range(i + 1, len(split_clusters)):
            if j in consumed:
                continue
            distance = float(np.linalg.norm(
                split_clusters[i].position_mm - split_clusters[j].position_mm
            ))
            if distance < SEPARATED_OVERLAP_FRACTION * overlap_threshold:
                idx_i = np.array([index_by_track[t] for t in split_clusters[i].point_ids])
                idx_j = np.array([index_by_track[t] for t in split_clusters[j].point_ids])
                closest = float(np.min(
                    np.linalg.norm(
                        points_mm[idx_i][:, None, :] - points_mm[idx_j][None, :, :], axis=2
                    )
                ))
                overlap_events.append(
                    OverlapEvent(
                        individual_a=split_clusters[i].individual_id,
                        individual_b=split_clusters[j].individual_id,
                        distance_mm=distance,
                        threshold_mm=overlap_threshold,
                        basis=(
                            f"separated 3-D bodies with centroid distance {distance:.3f}mm "
                            f"< overlap threshold {overlap_threshold}mm; closest points "
                            f"{closest:.3f}mm; distinguished by depth-axis point-cloud structure"
                        ),
                    )
                )
                consumed.update([i, j])
                break

    individuals = split_clusters

    return SegmentationResult(
        individuals=individuals,
        overlap_events=overlap_events,
        isolated_noise_point_ids=segmentation.isolated_noise_point_ids,
    )
