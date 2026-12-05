from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from .config import PipelineConfig
from .geometry import ContourSolid, layer_count_for_zmax, layer_id_from_z
from .io_utils import write_json


@dataclass
class VoxelData:
    centers: np.ndarray
    normals: np.ndarray
    raw_normals: np.ndarray
    layer: np.ndarray
    ix: np.ndarray
    iy: np.ndarray
    counts: np.ndarray
    confidence: np.ndarray
    density: np.ndarray
    weights: np.ndarray
    sparse_layer: np.ndarray
    filled: np.ndarray
    fill_source_layer: np.ndarray
    flip_flag: np.ndarray
    layer_counts: Dict[int, int]
    sparse_layers: List[int]
    flip_regions: List[Dict[str, Any]] = field(default_factory=list)
    normal_angle_report: Dict[str, Any] = field(default_factory=dict)


def _contour_guide_lookup(contours: Sequence[Dict]) -> Dict[int, Tuple[np.ndarray, np.ndarray]]:
    lookup: Dict[int, Tuple[np.ndarray, np.ndarray]] = {}
    for layer_contour in contours:
        layer = int(layer_contour["layer_id"])
        points: List[np.ndarray] = []
        normals: List[np.ndarray] = []
        for polygon in layer_contour["polygons"]:
            points.append(np.asarray(polygon["points"], dtype=float))
            normals.append(np.asarray(polygon["normals"], dtype=float))
        if points:
            lookup[layer] = (np.vstack(points), np.vstack(normals))
    return lookup


def _local_contour_guide(layer_value: int, xy: np.ndarray,
                         guide_lookup: Dict[int, Tuple[np.ndarray, np.ndarray]],
                         radius: float = 0.28) -> Optional[np.ndarray]:
    guide_data = guide_lookup.get(int(layer_value))
    if guide_data is None:
        return None
    contour_xy, contour_normals = guide_data
    distances = np.linalg.norm(contour_xy - xy[None, :], axis=1)
    nearest = int(np.argmin(distances))
    guide_2d = contour_normals[nearest]
    guide = np.array([guide_2d[0], guide_2d[1], 0.0], dtype=float)
    norm = float(np.linalg.norm(guide))
    return guide / max(norm, 1.0e-12)


def _estimate_neighborhood_normals(
    centers: np.ndarray,
    points: np.ndarray,
    cfg: PipelineConfig,
    fallback_normals: np.ndarray,
    fallback_confidence: np.ndarray,
    fallback_counts: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    normals = fallback_normals.copy()
    confidence = fallback_confidence.copy()
    counts = fallback_counts.copy()
    radius = float(cfg.neighbor_radius)
    for index, center in enumerate(centers):
        distances = np.linalg.norm(points - center, axis=1)
        neighbors = np.flatnonzero(distances <= radius)
        counts[index] = max(int(fallback_counts[index]), int(len(neighbors)))
        if len(neighbors) < 3:
            continue
        group_points = points[neighbors]
        centroid = np.mean(group_points, axis=0)
        centered = group_points - centroid
        covariance = (centered.T @ centered) / len(group_points)
        eigenvalues, eigenvectors = np.linalg.eigh(covariance)
        normals[index] = eigenvectors[:, 0]
        planarity = 1.0 - eigenvalues[0] / (float(np.sum(eigenvalues)) + 1.0e-12)
        support_factor = min(1.0, len(neighbors) / 8.0)
        confidence[index] = float(np.clip(planarity * support_factor, 0.15, 1.0))
    return normals, confidence, counts


def _cluster_flip_regions(vox: VoxelData, min_voxels: int = 2) -> List[Dict[str, Any]]:
    flip_indices = np.flatnonzero(vox.flip_flag)
    if len(flip_indices) == 0:
        return []
    key_to_index: Dict[Tuple[int, int, int], int] = {
        (int(vox.layer[index]), int(vox.ix[index]), int(vox.iy[index])): index for index in flip_indices
    }
    visited: Set[int] = set()
    regions: List[Dict[str, Any]] = []
    neighbor_offsets = [(dl, dx, dy) for dl in (-1, 0, 1) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    for start in flip_indices:
        if int(start) in visited:
            continue
        stack = [int(start)]
        visited.add(int(start))
        members: List[int] = []
        while stack:
            current = stack.pop()
            members.append(current)
            layer = int(vox.layer[current])
            ix = int(vox.ix[current])
            iy = int(vox.iy[current])
            for dl, dx, dy in neighbor_offsets:
                neighbor_key = (layer + dl, ix + dx, iy + dy)
                neighbor = key_to_index.get(neighbor_key)
                if neighbor is not None and neighbor not in visited:
                    visited.add(neighbor)
                    stack.append(neighbor)
        if len(members) < min_voxels:
            continue
        member_array = np.asarray(members, dtype=int)
        centers = vox.centers[member_array]
        angles = vox.normal_angle_report.get("per_voxel_angle", None)
        region = {
            "region_id": f"FLIP-{len(regions) + 1:02d}",
            "layer": int(np.median(vox.layer[member_array])),
            "layers": sorted(set(int(value) for value in vox.layer[member_array])),
            "center": np.mean(centers, axis=0).tolist(),
            "voxel_count": int(len(members)),
            "max_angle_deg": float(np.max(angles[member_array])) if angles is not None else 0.0,
            "reason": "sparse-layer PCA/contour guidance instability or adjacent-layer normal reversal",
        }
        regions.append(region)
    regions.sort(key=lambda item: (item["layer"], item["region_id"]))
    for index, region in enumerate(regions, start=1):
        region["region_id"] = f"FLIP-{index:02d}"
    return regions


def build_voxel_data(sample: Dict[str, Any], cfg: PipelineConfig) -> VoxelData:
    points = np.asarray(sample["points"], dtype=float)
    contours = sample["contours"]
    h = float(cfg.layer_height)
    xy = float(cfg.downsample_xy)

    layer = layer_id_from_z(points[:, 2], h, cfg.layer_origin)
    origin_xy = np.array(
        [np.floor(np.min(points[:, 0]) / xy) * xy - xy, np.floor(np.min(points[:, 1]) / xy) * xy - xy],
        dtype=float,
    )
    ix = np.floor((points[:, 0] - origin_xy[0]) / xy).astype(np.int64)
    iy = np.floor((points[:, 1] - origin_xy[1]) / xy).astype(np.int64)

    voxel_coordinates = np.column_stack([layer, ix, iy])
    unique_coordinates, inverse = np.unique(voxel_coordinates, axis=0, return_inverse=True)
    order = np.argsort(inverse, kind="stable")
    sorted_inverse = inverse[order]
    boundaries = np.flatnonzero(np.diff(sorted_inverse)) + 1
    splits = np.concatenate(([0], boundaries, [len(order)]))

    centers: List[np.ndarray] = []
    raw_normals: List[np.ndarray] = []
    counts: List[int] = []
    confidence: List[float] = []
    voxel_layers: List[int] = []
    voxel_ix: List[int] = []
    voxel_iy: List[int] = []

    for group_index in range(len(unique_coordinates)):
        start, end = int(splits[group_index]), int(splits[group_index + 1])
        group_points = points[order[start:end]]
        count = len(group_points)
        centroid = np.mean(group_points, axis=0)
        if count >= 3:
            centered = group_points - centroid
            covariance = (centered.T @ centered) / count
            eigenvalues, eigenvectors = np.linalg.eigh(covariance)
            normal = eigenvectors[:, 0].copy()
            planarity = float(1.0 - eigenvalues[0] / (float(np.sum(eigenvalues)) + 1.0e-12))
            conf = float(np.clip(planarity, 0.15, 1.0))
        else:
            normal = np.array([0.0, 0.0, 1.0])
            conf = 0.18
        layer_value = int(unique_coordinates[group_index, 0])
        ix_value = int(unique_coordinates[group_index, 1])
        iy_value = int(unique_coordinates[group_index, 2])
        centers.append(centroid)
        raw_normals.append(normal)
        counts.append(count)
        confidence.append(conf)
        voxel_layers.append(layer_value)
        voxel_ix.append(ix_value)
        voxel_iy.append(iy_value)

    center_array = np.asarray(centers, dtype=float)
    raw_normal_array = np.asarray(raw_normals, dtype=float)
    count_array = np.asarray(counts, dtype=np.int64)
    confidence_array = np.asarray(confidence, dtype=float)
    raw_normal_array, confidence_array, count_array = _estimate_neighborhood_normals(
        center_array, points, cfg, raw_normal_array, confidence_array, count_array
    )
    layer_array = np.asarray(voxel_layers, dtype=np.int64)
    ix_array = np.asarray(voxel_ix, dtype=np.int64)
    iy_array = np.asarray(voxel_iy, dtype=np.int64)
    density_array = count_array / (xy * xy * max(h, 1.0e-6))
    weight_array = density_array * confidence_array

    guide_lookup = _contour_guide_lookup(contours)
    guided_normals = raw_normal_array.copy()
    for layer_value in np.unique(layer_array):
        row_mask = layer_array == layer_value
        guide_data = guide_lookup.get(int(layer_value))
        if guide_data is None:
            continue
        contour_xy, contour_normals = guide_data
        voxel_xy = center_array[row_mask, :2]
        distances = np.linalg.norm(voxel_xy[None, :, :] - contour_xy[:, None, :], axis=2)
        nearest = np.argmin(distances, axis=0)
        guide = np.column_stack([contour_normals[nearest], np.zeros(len(nearest))])
        guide /= np.maximum(np.linalg.norm(guide, axis=1, keepdims=True), 1.0e-12)
        layer_rows = np.flatnonzero(row_mask)
        flip_local = np.sum(guided_normals[layer_rows] * guide, axis=1) < 0.0
        guided_normals[layer_rows[flip_local]] *= -1.0

    solid = ContourSolid(contours, h)
    plus_points = center_array + guided_normals * 0.12
    minus_points = center_array - guided_normals * 0.12
    inside_plus = solid.inside(plus_points)
    inside_minus = solid.inside(minus_points)
    inward_candidate = inside_plus & ~inside_minus
    guided_normals[inward_candidate] *= -1.0
    orientation_decisive = inside_plus != inside_minus
    guided_normals /= np.maximum(np.linalg.norm(guided_normals, axis=1, keepdims=True), 1.0e-12)

    z_max = float(sample["manifest"].get("bounds_max", [0, 0, np.max(points[:, 2])])[2] - 0.55)
    total_layers = layer_count_for_zmax(z_max, h, cfg.layer_origin)
    layer_counts = {int(layer_value): int(np.sum(layer == layer_value)) for layer_value in range(total_layers)}
    low_voxel_ratio = {}
    for layer_value in range(total_layers):
        layer_voxel_mask = layer_array == layer_value
        if np.any(layer_voxel_mask):
            low_voxel_ratio[layer_value] = float(np.mean(count_array[layer_voxel_mask] < int(cfg.min_voxel_points)))
        else:
            low_voxel_ratio[layer_value] = 1.0
    sparse_layers = [
        layer_value
        for layer_value in range(total_layers)
        if layer_counts.get(layer_value, 0) < int(cfg.min_layer_points)
        or low_voxel_ratio.get(layer_value, 1.0) >= 0.25
    ]
    sparse_layer_mask = np.isin(layer_array, np.asarray(sparse_layers, dtype=np.int64))

    final_normals = guided_normals.copy()
    filled = np.zeros(len(center_array), dtype=bool)
    fill_source = np.full(len(center_array), -1, dtype=np.int64)
    valid_reference_mask = ~np.isin(layer_array, np.asarray(sparse_layers, dtype=np.int64))

    sparse_layer_set = {int(value) for value in sparse_layers}
    for sparse_layer in sparse_layers:
        target_rows = np.flatnonzero(layer_array == sparse_layer)
        if len(target_rows) == 0:
            continue
        reference_rows = np.flatnonzero(valid_reference_mask)
        for row in target_rows:
            exact_mask = (
                (ix_array[reference_rows] == ix_array[row])
                & (iy_array[reference_rows] == iy_array[row])
            )
            chosen_rows = reference_rows[exact_mask]
            if len(chosen_rows) == 0:
                xy_distances = np.linalg.norm(
                    center_array[reference_rows, :2] - center_array[row, :2], axis=1
                )
                nearest_order = np.argsort(xy_distances)
                nearby_positions = [
                    position
                    for position in nearest_order
                    if xy_distances[position] <= cfg.neighbor_radius * 1.5
                ][:8]
                chosen_rows = reference_rows[np.asarray(nearby_positions, dtype=np.int64)]
            if len(chosen_rows) == 0:
                continue
            anchor_scores = confidence_array[chosen_rows] - 0.02 * np.abs(
                layer_array[chosen_rows] - sparse_layer
            )
            anchor = int(chosen_rows[int(np.argmax(anchor_scores))])
            candidate_normals = guided_normals[chosen_rows].copy()
            anchor_normal = guided_normals[anchor]
            for candidate_index in range(len(candidate_normals)):
                if float(np.dot(candidate_normals[candidate_index], anchor_normal)) < 0.0:
                    candidate_normals[candidate_index] *= -1.0
            fused_normal = np.mean(candidate_normals, axis=0)
            fused_normal /= max(float(np.linalg.norm(fused_normal)), 1.0e-12)
            final_normals[row] = fused_normal
            filled[row] = True
            fill_source[row] = int(layer_array[anchor])

    for row in np.flatnonzero(sparse_layer_mask):
        contour_guide = _local_contour_guide(
            int(layer_array[row]), center_array[row, :2], guide_lookup
        )
        if contour_guide is None:
            continue
        blended = 0.50 * final_normals[row] + 0.50 * contour_guide
        final_normals[row] = blended / max(float(np.linalg.norm(blended)), 1.0e-12)

    final_normals /= np.maximum(np.linalg.norm(final_normals, axis=1, keepdims=True), 1.0e-12)

    correction_angle = np.degrees(
        np.arccos(np.clip(np.sum(guided_normals * final_normals, axis=1), -1.0, 1.0))
    )
    adjacent_flip = np.zeros(len(center_array), dtype=bool)
    key_map: Dict[Tuple[int, int], List[Tuple[int, int, np.ndarray]]] = {}
    for row in range(len(center_array)):
        key_map.setdefault((int(ix_array[row]), int(iy_array[row])), []).append(
            (int(layer_array[row]), row, guided_normals[row])
        )
    for entries in key_map.values():
        entries.sort(key=lambda item: item[0])
        for previous, current in zip(entries[:-1], entries[1:]):
            angle = float(np.degrees(np.arccos(np.clip(float(np.dot(previous[2], current[2])), -1.0, 1.0))))
            if angle >= float(cfg.normal_flip_angle_deg):
                adjacent_flip[previous[1]] = True
                adjacent_flip[current[1]] = True

    flip_flag = sparse_layer_mask & (
        adjacent_flip
        | (confidence_array < 0.55)
        | (correction_angle > cfg.normal_flip_angle_deg)
    )

    vox = VoxelData(
        centers=center_array,
        normals=final_normals,
        raw_normals=guided_normals,
        layer=layer_array,
        ix=ix_array,
        iy=iy_array,
        counts=count_array,
        confidence=confidence_array,
        density=density_array,
        weights=weight_array,
        sparse_layer=sparse_layer_mask,
        filled=filled,
        fill_source_layer=fill_source,
        flip_flag=flip_flag,
        layer_counts=layer_counts,
        sparse_layers=sparse_layers,
    )
    vox.flip_regions = _cluster_flip_regions(vox)
    return vox


def evaluate_voxel_normal_accuracy(vox: VoxelData, sample: Dict[str, Any], cfg: PipelineConfig) -> Dict[str, Any]:
    from .geometry import nearest_primitive, sdf_gradient

    points = vox.centers
    _, _, primitive_index = nearest_primitive(points, sample["primitives"])
    analytic = np.empty_like(points)
    for primitive_index_value in np.unique(primitive_index):
        rows = np.flatnonzero(primitive_index == primitive_index_value)
        analytic[rows] = sdf_gradient(sample["primitives"][int(primitive_index_value)], points[rows])
    angles = np.degrees(
        np.arccos(np.clip(np.sum(vox.normals * analytic, axis=1), -1.0, 1.0))
    )
    reference_points = np.asarray(sample["points"], dtype=float)
    reference_normals = np.asarray(sample["reference_normals"], dtype=float)
    nearest_reference = np.empty(len(points), dtype=np.int64)
    for start in range(0, len(points), 256):
        batch = points[start : start + 256]
        squared = np.sum((batch[:, None, :] - reference_points[None, :, :]) ** 2, axis=2)
        nearest_reference[start : start + len(batch)] = np.argmin(squared, axis=1)
    reference_angles = np.degrees(
        np.arccos(
            np.clip(
                np.sum(vox.normals * reference_normals[nearest_reference], axis=1),
                -1.0,
                1.0,
            )
        )
    )
    filled_angles = angles[vox.filled]
    sparse_angles = angles[vox.sparse_layer]
    filled_reference_angles = reference_angles[vox.filled]
    sparse_reference_angles = reference_angles[vox.sparse_layer]
    report = {
        "all_max_angle_deg": float(np.max(angles)) if len(angles) else 0.0,
        "all_mean_angle_deg": float(np.mean(angles)) if len(angles) else 0.0,
        "filled_max_angle_deg": float(np.max(filled_angles)) if len(filled_angles) else 0.0,
        "filled_mean_angle_deg": float(np.mean(filled_angles)) if len(filled_angles) else 0.0,
        "sparse_max_angle_deg": float(np.max(sparse_angles)) if len(sparse_angles) else 0.0,
        "threshold_deg": float(cfg.normal_angle_tol_deg),
        "reference_all_max_angle_deg": float(np.max(reference_angles)) if len(reference_angles) else 0.0,
        "reference_filled_max_angle_deg": float(np.max(filled_reference_angles)) if len(filled_reference_angles) else 0.0,
        "reference_sparse_max_angle_deg": float(np.max(sparse_reference_angles)) if len(sparse_reference_angles) else 0.0,
        "reference_sparse_mean_angle_deg": float(np.mean(sparse_reference_angles)) if len(sparse_reference_angles) else 0.0,
        "sparse_within_tolerance_ratio": float(np.mean(sparse_angles <= cfg.normal_angle_tol_deg)) if len(sparse_angles) else 1.0,
        "filled_within_tolerance_ratio": float(np.mean(filled_angles <= cfg.normal_angle_tol_deg)) if len(filled_angles) else 1.0,
        "passed": bool(len(sparse_angles) == 0 or np.max(sparse_angles) <= cfg.normal_angle_tol_deg),
        "per_voxel_angle": angles,
        "per_voxel_reference_angle": reference_angles,
    }
    vox.normal_angle_report = report
    vox.flip_regions = _cluster_flip_regions(vox)
    return report


def save_layer_artifacts(cache_dir: Path | str, vox: VoxelData, signature: str) -> Path:
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    write_json(cache_path / "cache_meta.json", {"signature": signature, "layers": sorted(set(int(x) for x in vox.layer))})
    for layer_value in sorted(set(int(x) for x in vox.layer)):
        mask = vox.layer == layer_value
        np.savez_compressed(
            cache_path / f"layer_{layer_value:03d}.npz",
            signature=np.asarray(signature),
            centers=vox.centers[mask],
            normals=vox.normals[mask],
            raw_normals=vox.raw_normals[mask],
            ix=vox.ix[mask],
            iy=vox.iy[mask],
            counts=vox.counts[mask],
            confidence=vox.confidence[mask],
            density=vox.density[mask],
            weights=vox.weights[mask],
            filled=vox.filled[mask],
            fill_source_layer=vox.fill_source_layer[mask],
            flip_flag=vox.flip_flag[mask],
        )
    return cache_path


def restore_cached_layers(vox: VoxelData, cache_dir: Path | str, signature: str,
                          recompute_layers: Optional[Set[int]] = None) -> List[int]:
    cache_path = Path(cache_dir)
    meta_path = cache_path / "cache_meta.json"
    if not meta_path.exists():
        return []
    from .io_utils import read_json

    meta = read_json(meta_path)
    if meta.get("signature") != signature:
        return []
    restored: List[int] = []
    recompute_layers = recompute_layers or set()
    for layer_value in sorted(set(int(x) for x in vox.layer)):
        if layer_value in recompute_layers:
            continue
        artifact_path = cache_path / f"layer_{layer_value:03d}.npz"
        if not artifact_path.exists():
            continue
        artifact = np.load(artifact_path)
        mask = vox.layer == layer_value
        if int(mask.sum()) != len(artifact["normals"]):
            continue
        vox.normals[mask] = artifact["normals"]
        vox.raw_normals[mask] = artifact["raw_normals"]
        vox.filled[mask] = artifact["filled"]
        vox.fill_source_layer[mask] = artifact["fill_source_layer"]
        vox.flip_flag[mask] = artifact["flip_flag"]
        restored.append(layer_value)
    vox.flip_regions = _cluster_flip_regions(vox)
    return restored
