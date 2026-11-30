"""Marking-aware edge restoration and exemplar-based stain completion."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .geometry import Camera, SurfaceLayout, sample_nearest
from .imageops import (
    box_filter,
    connected_components,
    dilate,
    erode,
    grayscale,
)


def project_atlas_mask(
    camera: Camera, layout: SurfaceLayout, mask: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    world = layout.atlas_to_world()
    u, v, valid = camera.project(world)
    sampled = sample_nearest(mask, u, v, valid)
    return sampled, valid


def _image_pixels_to_atlas(
    camera: Camera, layout: SurfaceLayout
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    height, width = camera.height, camera.width
    vv, uu = np.indices((height, width), dtype=np.float64)
    world, valid = camera.ray_ground_intersection(uu + 0.5, vv + 0.5)
    valid &= layout.inside_world(world)
    atlas_x, atlas_y = layout.world_to_atlas(world)
    return atlas_x, atlas_y, valid


def fuse_marking_labels(
    cameras: list[Camera], masks: list[np.ndarray], layout: SurfaceLayout
) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
    projections: list[np.ndarray] = []
    valid_maps: list[np.ndarray] = []
    labels_seen: set[int] = {0}
    splat_votes: dict[int, np.ndarray] = {}
    for camera, mask in zip(cameras, masks, strict=True):
        projected, valid = project_atlas_mask(camera, layout, mask)
        projected = projected.astype(np.int32)
        projections.append(projected)
        valid_maps.append(valid)
        labels_seen.update(int(value) for value in np.unique(projected[valid]))
        atlas_x, atlas_y, image_valid = _image_pixels_to_atlas(camera, layout)
        xi = np.rint(atlas_x).astype(np.int64)
        yi = np.rint(atlas_y).astype(np.int64)
        inside = (
            image_valid
            & (xi >= 0)
            & (yi >= 0)
            & (xi < layout.width)
            & (yi < layout.height)
        )
        for label in np.unique(mask):
            if int(label) <= 0:
                continue
            labels_seen.add(int(label))
            if int(label) not in splat_votes:
                splat_votes[int(label)] = np.zeros(
                    (layout.height, layout.width), dtype=np.float64
                )
            selected = inside & (mask == label)
            np.add.at(splat_votes[int(label)], (yi[selected], xi[selected]), 1.0)
    if max(labels_seen) > 255:
        raise ValueError("Marking labels must fit in uint8")
    mark_votes = np.zeros((layout.height, layout.width), dtype=np.float64)
    for votes in splat_votes.values():
        mark_votes += votes
    mark_union = mark_votes > 0
    mark_union = erode(dilate(mark_union, 1), 1)
    fused = np.zeros((layout.height, layout.width), dtype=np.uint8)
    if labels_seen:
        candidate = np.zeros((layout.height, layout.width), dtype=np.float64)
        for label, votes in splat_votes.items():
            selected = mark_union & (votes > candidate)
            fused[selected] = label
            candidate[selected] = votes[selected]
    unassigned = mark_union & (fused == 0)
    for _ in range(3):
        if not np.any(unassigned):
            break
        for label in sorted(splat_votes):
            nearby = dilate(fused == label, 1)
            selected = unassigned & nearby
            fused[selected] = label
            unassigned[selected] = False
    confidence = np.ones_like(mark_votes, dtype=np.float64)
    if np.any(mark_union):
        confidence[mark_union] = np.clip(
            mark_votes[mark_union] / 8.0, 0.0, 1.0
        )
    return fused, confidence, projections


def fuse_stain_mask(
    cameras: list[Camera], masks: list[np.ndarray], layout: SurfaceLayout
) -> tuple[np.ndarray, np.ndarray, list[np.ndarray]]:
    projections: list[np.ndarray] = []
    valid_maps: list[np.ndarray] = []
    stain_votes = np.zeros((layout.height, layout.width), dtype=np.float64)
    valid_votes = np.zeros((layout.height, layout.width), dtype=np.float64)
    for camera, mask in zip(cameras, masks, strict=True):
        projected, valid = project_atlas_mask(camera, layout, mask)
        projections.append(projected.astype(np.uint8))
        valid_maps.append(valid)
        stain_votes += valid & (projected > 0)
        valid_votes += valid
        atlas_x, atlas_y, image_valid = _image_pixels_to_atlas(camera, layout)
        xi = np.rint(atlas_x).astype(np.int64)
        yi = np.rint(atlas_y).astype(np.int64)
        inside = (
            image_valid
            & (xi >= 0)
            & (yi >= 0)
            & (xi < layout.width)
            & (yi < layout.height)
        )
        selected = inside & (mask > 0)
        np.add.at(stain_votes, (yi[selected], xi[selected]), 1.0)
    fused_binary = stain_votes >= np.maximum(1.0, np.ceil(valid_votes * 0.35))
    fused_binary &= valid_votes > 0
    confidence = stain_votes / np.maximum(valid_votes, 1.0)
    return fused_binary, confidence, projections


def restore_marking_edges(
    diffuse: np.ndarray,
    marking_labels: np.ndarray,
    *,
    radius: int = 2,
    blend: float = 0.84,
) -> tuple[np.ndarray, np.ndarray]:
    marking = marking_labels > 0
    if not np.any(marking):
        return diffuse.copy(), np.zeros_like(marking)
    band = dilate(marking, radius) & ~erode(marking, radius)
    fg_weight = marking.astype(np.float64)
    bg_weight = (~marking).astype(np.float64)
    fg_norm = box_filter(fg_weight, radius)
    bg_norm = box_filter(bg_weight, radius)
    fg_mean = box_filter(diffuse * fg_weight[..., None], radius) / np.maximum(
        fg_norm[..., None], 1e-6
    )
    bg_mean = box_filter(diffuse * bg_weight[..., None], radius) / np.maximum(
        bg_norm[..., None], 1e-6
    )
    marking_values = np.asarray(diffuse[marking], dtype=np.float64).reshape(-1, 3)
    marking_luma = grayscale(marking_values)
    if marking_luma.size:
        high_cut = float(np.percentile(marking_luma, 80.0))
        paint_values = marking_values[marking_luma >= high_cut]
        if paint_values.size == 0:
            paint_values = marking_values
        paint_color = np.percentile(
            np.asarray(paint_values, dtype=np.float64).reshape(-1, 3),
            90.0,
            axis=0,
        )
    else:
        paint_color = np.array([0.86, 0.85, 0.80])
    detail = diffuse - box_filter(diffuse, max(1, radius))
    paint_field = paint_color[None, None, :] + 0.20 * detail
    target = np.where(marking[..., None], paint_field, bg_mean)
    restored = diffuse.copy()
    restored[marking] = (
        0.94 * target[marking] + 0.06 * diffuse[marking]
    )
    background_band = band & ~marking
    restored[background_band] = (
        0.18 * target[background_band]
        + 0.82 * diffuse[background_band]
    )
    return np.clip(restored, 0.0, 1.0), band


def _patch_candidate_data(
    diffuse: np.ndarray,
    labels: np.ndarray,
    stain: np.ndarray,
    centers: np.ndarray,
    patch_size: int,
) -> dict[str, np.ndarray]:
    radius = patch_size // 2
    offsets_y, offsets_x = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    rows = centers[:, 0][:, None, None] + offsets_y[None, :, :]
    cols = centers[:, 1][:, None, None] + offsets_x[None, :, :]
    rgb = diffuse[rows, cols]
    label_patches = labels[rows, cols]
    stain_patches = stain[rows, cols]
    gray = grayscale(rgb)
    gy, gx = np.gradient(gray, axis=(1, 2))
    gxx = np.sum(gx * gx, axis=(1, 2))
    gyy = np.sum(gy * gy, axis=(1, 2))
    gxy = np.sum(gx * gy, axis=(1, 2))
    angle = 0.5 * np.arctan2(2.0 * gxy, gxx - gyy)
    magnitude = np.sqrt((gxx - gyy) ** 2 + 4.0 * gxy**2)
    return {
        "centers": centers,
        "rows": rows,
        "cols": cols,
        "rgb": rgb,
        "labels": label_patches,
        "stain": stain_patches,
        "angle": angle,
        "magnitude": magnitude,
        "valid": ~np.any(stain_patches, axis=(1, 2)),
    }


def _nearest_clean_fill(
    diffuse: np.ndarray, region: np.ndarray, stain: np.ndarray
) -> np.ndarray:
    result = diffuse.copy()
    ys, xs = np.nonzero(region)
    if not len(ys):
        return result
    clean_y, clean_x = np.nonzero(~stain)
    for y, x in zip(ys, xs):
        distances = (clean_y - y) ** 2 + (clean_x - x) ** 2
        index = int(np.argmin(distances))
        result[y, x] = diffuse[clean_y[index], clean_x[index]]
    return result


def synthesize_stain_regions(
    diffuse: np.ndarray,
    stain_mask: np.ndarray,
    marking_labels: np.ndarray,
    *,
    patch_size: int = 9,
    donor_search_radius: int = 52,
    donor_stride: int = 2,
    color_weight: float = 1.0,
    label_weight: float = 0.18,
    orientation_weight: float = 0.10,
    distance_weight: float = 0.015,
    active_mask: np.ndarray | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Fill each stain component with deterministic surrounding exemplar patches."""

    stain = np.asarray(stain_mask, dtype=bool)
    if not np.any(stain):
        return diffuse.copy(), []
    patch_size = max(5, int(patch_size) | 1)
    radius = patch_size // 2
    labels = np.asarray(marking_labels, dtype=np.uint16)
    region_map, region_count = connected_components(stain)
    result = diffuse.copy()
    records: list[dict[str, Any]] = []
    height, width = diffuse.shape[:2]
    offsets_y, offsets_x = np.mgrid[-radius : radius + 1, -radius : radius + 1]

    for region_id in range(1, region_count + 1):
        region = region_map == region_id
        if active_mask is not None and not np.any(region & np.asarray(active_mask, dtype=bool)):
            continue
        ys, xs = np.nonzero(region)
        if not len(ys):
            continue
        y0, y1 = int(ys.min()), int(ys.max())
        x0, x1 = int(xs.min()), int(xs.max())
        search_y0 = max(radius, y0 - donor_search_radius)
        search_y1 = min(height - radius - 1, y1 + donor_search_radius)
        search_x0 = max(radius, x0 - donor_search_radius)
        search_x1 = min(width - radius - 1, x1 + donor_search_radius)
        stride = max(1, int(donor_stride))
        candidate_y = np.arange(search_y0, search_y1 + 1, stride)
        candidate_x = np.arange(search_x0, search_x1 + 1, stride)
        cy, cx = np.meshgrid(candidate_y, candidate_x, indexing="ij")
        centers = np.stack([cy.ravel(), cx.ravel()], axis=1).astype(np.int64)
        if not len(centers):
            result = _nearest_clean_fill(result, region, stain)
            records.append(
                {
                    "region_id": region_id,
                    "pixel_count": int(region.sum()),
                    "bbox": [x0, y0, x1, y1],
                    "fallback": True,
                    "source_positions": [],
                }
            )
            continue
        candidate = _patch_candidate_data(diffuse, labels, stain, centers, patch_size)
        valid_candidates = candidate["valid"]
        if not np.any(valid_candidates):
            result = _nearest_clean_fill(result, region, stain)
            records.append(
                {
                    "region_id": region_id,
                    "pixel_count": int(region.sum()),
                    "bbox": [x0, y0, x1, y1],
                    "fallback": True,
                    "source_positions": [],
                }
            )
            continue

        unfilled = region.copy()
        source_positions: list[dict[str, Any]] = []
        max_rounds = max(4, int(math.ceil(math.sqrt(region.sum())) / max(1, patch_size // 2)) + 12)
        for _round in range(max_rounds):
            if not np.any(unfilled):
                break
            frontier = unfilled & dilate(unfilled, 1) & dilate(~unfilled, 1)
            if not np.any(frontier):
                frontier = unfilled
            frontier_y, frontier_x = np.nonzero(frontier)
            # Space the target patches so each exemplar covers a patch-sized area.
            sample_step = max(2, patch_size // 2)
            target_centers = np.stack(
                [frontier_y[::sample_step], frontier_x[::sample_step]], axis=1
            )
            if not len(target_centers):
                target_centers = np.array([[frontier_y[0], frontier_x[0]]])
            filled_any = False
            for target_y, target_x in target_centers:
                patch_rows = target_y + offsets_y
                patch_cols = target_x + offsets_x
                inside = (
                    (patch_rows >= 0)
                    & (patch_rows < height)
                    & (patch_cols >= 0)
                    & (patch_cols < width)
                )
                if not np.all(inside):
                    continue
                target_stain = stain[patch_rows, patch_cols]
                target_unknown = unfilled[patch_rows, patch_cols]
                if not np.any(target_unknown):
                    continue
                target_known = ~target_stain
                target_labels = labels[patch_rows, patch_cols]
                target_rgb = result[patch_rows, patch_cols]
                known_count = int(target_known.sum())

                valid_index = np.nonzero(valid_candidates)[0]
                label_mismatch = np.mean(
                    candidate["labels"][valid_index][:, target_unknown]
                    != target_labels[target_unknown][None, :],
                    axis=1,
                )
                if known_count:
                    diff = candidate["rgb"][valid_index][:, target_known] - target_rgb[target_known][None, :, :]
                    color_error = np.mean(diff * diff, axis=(1, 2))
                else:
                    color_error = np.zeros(len(valid_index), dtype=np.float64)

                known_weight = target_known.astype(np.float64)
                target_gray = grayscale(result)[patch_rows, patch_cols]
                target_gy, target_gx = np.gradient(target_gray)
                t_gxx = float(np.sum(known_weight * target_gx * target_gx))
                t_gyy = float(np.sum(known_weight * target_gy * target_gy))
                t_gxy = float(np.sum(known_weight * target_gx * target_gy))
                target_angle = 0.5 * np.arctan2(2.0 * t_gxy, t_gxx - t_gyy)
                target_magnitude = float(np.sqrt((t_gxx - t_gyy) ** 2 + 4.0 * t_gxy**2))
                if target_magnitude > 1e-6:
                    orientation_error = 0.5 * (
                        1.0 - np.abs(np.cos(2.0 * (candidate["angle"][valid_index] - target_angle)))
                    )
                else:
                    orientation_error = np.zeros(len(valid_index), dtype=np.float64)

                distance = np.sqrt(
                    (candidate["centers"][valid_index, 0] - target_y) ** 2
                    + (candidate["centers"][valid_index, 1] - target_x) ** 2
                )
                distance_penalty = distance / max(donor_search_radius, 1)
                score = (
                    color_weight * color_error
                    + label_weight * label_mismatch
                    + orientation_weight * orientation_error
                    + distance_weight * distance_penalty
                )
                best_local = int(np.argmin(score))
                best = int(valid_index[best_local])
                donor_y = int(candidate["centers"][best, 0])
                donor_x = int(candidate["centers"][best, 1])
                fill_rows = patch_rows[target_unknown]
                fill_cols = patch_cols[target_unknown]
                donor_rows = donor_y + offsets_y[target_unknown]
                donor_cols = donor_x + offsets_x[target_unknown]
                result[fill_rows, fill_cols] = diffuse[donor_rows, donor_cols]
                unfilled[fill_rows, fill_cols] = False
                filled_any = True
                source_positions.append(
                    {
                        "target": [int(target_x), int(target_y)],
                        "source": [int(donor_x), int(donor_y)],
                        "score": round(float(score[best_local]), 8),
                        "filled_pixels": int(len(fill_rows)),
                    }
                )
            if not filled_any:
                break
        if np.any(unfilled):
            result = _nearest_clean_fill(result, region, stain)

        ring = dilate(region, 4) & ~region & ~stain
        if np.any(ring):
            ring_color = np.median(result[ring], axis=0)
            residual = float(np.mean(np.abs(result[region] - ring_color[None, :])))
        else:
            residual = float("nan")
        observed_difference = float(
            np.mean(np.abs(result[region] - diffuse[region]))
        )
        unique_sources = sorted(
            {(entry["source"][0], entry["source"][1]) for entry in source_positions}
        )
        source_bbox = (
            [
                min(item[0] for item in unique_sources),
                min(item[1] for item in unique_sources),
                max(item[0] for item in unique_sources),
                max(item[1] for item in unique_sources),
            ]
            if unique_sources
            else None
        )
        records.append(
            {
                "region_id": region_id,
                "pixel_count": int(region.sum()),
                "bbox": [x0, y0, x1, y1],
                "residual": residual,
                "observed_difference": observed_difference,
                "source_bbox": source_bbox,
                "source_positions": source_positions,
                "fallback": False,
            }
        )
    result = np.clip(result, 0.0, 1.0)
    return result, records
