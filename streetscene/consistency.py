"""Cross-view depth reprojection, threshold masks and object attribution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .renderer import RenderOutput


@dataclass
class DirectionConsistency:
    report: dict[str, Any]
    mismatch_mask: np.ndarray
    region_mask: np.ndarray
    coverage_mask: np.ndarray
    target_source_object: np.ndarray
    depth_error: np.ndarray


@dataclass
class PairConsistency:
    report: dict[str, Any]
    directions: dict[str, DirectionConsistency]


@dataclass
class MultiViewConsistency:
    report: dict[str, Any]
    pairs: list[PairConsistency]

    def direction_masks(self) -> dict[str, np.ndarray]:
        masks: dict[str, np.ndarray] = {}
        for pair in self.pairs:
            for direction in pair.directions.values():
                masks[direction.report["direction_id"]] = direction.mismatch_mask
        return masks

    def region_masks(self) -> dict[str, np.ndarray]:
        masks: dict[str, np.ndarray] = {}
        for pair in self.pairs:
            for direction in pair.directions.values():
                masks[direction.report["direction_id"]] = direction.region_mask
        return masks


def check_adjacent_views(
    view_outputs: dict[str, RenderOutput],
    cameras: dict[str, dict[str, Any]],
    view_order: list[str],
    *,
    scene: dict[str, Any],
    threshold_m: float = 0.25,
    min_region_pixels: int = 12,
) -> MultiViewConsistency:
    if threshold_m <= 0:
        raise ValueError("threshold_m must be positive")
    pairs: list[PairConsistency] = []
    pair_reports: list[dict[str, Any]] = []
    for pair_index, (left, right) in enumerate(zip(view_order, view_order[1:]), start=1):
        pair_id = f"PAIR{pair_index:03d}-{left.upper()}-{right.upper()}"
        directions: dict[str, DirectionConsistency] = {}
        direction_reports = []
        for source_name, target_name in ((left, right), (right, left)):
            result = reproject_depth(
                view_outputs[source_name],
                cameras[source_name],
                view_outputs[target_name],
                cameras[target_name],
                scene=scene,
                threshold_m=threshold_m,
                min_region_pixels=min_region_pixels,
                direction_id=f"DIR-{pair_id}-{source_name.upper()}-TO-{target_name.upper()}",
            )
            directions[result.report["direction_id"]] = result
            direction_reports.append(result.report)
        combined = _combine_direction_stats(direction_reports)
        pair_report = {
            "pair_id": pair_id,
            "source_views": [left, right],
            "directions": direction_reports,
            "combined": combined,
            "neighbor_order": "requested target view list order",
        }
        pairs.append(PairConsistency(report=pair_report, directions=directions))
        pair_reports.append(pair_report)

    report = {
        "schema_version": "1.0",
        "method": (
            "以源视角相机内参/外参反投影每个有效深度像素到世界坐标，再投影到目标视角，"
            "与目标视角实际相机空间 z 深度逐像素比较；同一目标像素取最近源深度。"
        ),
        "threshold_m": round(float(threshold_m), 6),
        "min_region_pixels": int(min_region_pixels),
        "interpretation_note": (
            "超阈值像素包含真实几何不一致，也包含视角间遮挡/离散化造成的可见面切换；"
            "regions 同时给出源/目标物体编号，研究员应结合 dominant_target_object 判断它是"
            "同一建筑的深度矛盾还是不同建筑/地面之间的遮挡边界。"
        ),
        "view_order": list(view_order),
        "adjacent_pair_count": len(pairs),
        "pairs": pair_reports,
        "summary": _summary_from_pairs(pair_reports, threshold_m),
    }
    return MultiViewConsistency(report=report, pairs=pairs)


def reproject_depth(
    source: RenderOutput,
    source_camera: dict[str, Any],
    target: RenderOutput,
    target_camera: dict[str, Any],
    *,
    scene: dict[str, Any],
    threshold_m: float,
    min_region_pixels: int,
    direction_id: str,
) -> DirectionConsistency:
    source_valid_rows, source_valid_cols = np.nonzero(source.valid_mask)
    source_depth = source.depth_m[source_valid_rows, source_valid_cols].astype(np.float64)
    world_points = backproject_pixels(
        source_valid_rows,
        source_valid_cols,
        source_depth,
        source_camera,
    )
    target_rows, target_cols, target_z, front = project_world_points(world_points, target_camera)
    height, width = target.depth_m.shape
    coverage = (
        front
        & (target_rows >= 0)
        & (target_rows < height)
        & (target_cols >= 0)
        & (target_cols < width)
    )
    coverage_indices = np.nonzero(coverage)[0]
    target_rows_valid = target_rows[coverage_indices]
    target_cols_valid = target_cols[coverage_indices]
    target_z_valid = target_z[coverage_indices]
    source_indices = coverage_indices
    target_valid_surface = target.valid_mask[target_rows_valid, target_cols_valid]
    final_coverage = target_valid_surface
    target_rows_final = target_rows_valid[final_coverage]
    target_cols_final = target_cols_valid[final_coverage]
    target_z_final = target_z_valid[final_coverage]
    source_indices_final = source_indices[final_coverage]
    target_actual_depth = target.depth_m[target_rows_final, target_cols_final].astype(np.float64)
    depth_error_flat = np.abs(target_z_final - target_actual_depth)

    coverage_mask = np.zeros((height, width), dtype=bool)
    mismatch_mask = np.zeros((height, width), dtype=bool)
    depth_error = np.full((height, width), np.nan, dtype=np.float32)
    target_source_object = np.full((height, width), -1, dtype=np.int32)
    target_source_depth = np.full((height, width), np.inf, dtype=np.float64)

    # For duplicate target pixels choose the nearest reprojected source sample.
    order = np.argsort(-target_z_final)
    for index in order:
        row = int(target_rows_final[index])
        col = int(target_cols_final[index])
        coverage_mask[row, col] = True
        depth_error[row, col] = float(depth_error_flat[index])
        if target_z_final[index] < target_source_depth[row, col]:
            target_source_depth[row, col] = float(target_z_final[index])
            target_source_object[row, col] = int(
                source.object_id[
                    int(source_valid_rows[source_indices_final[index]]),
                    int(source_valid_cols[source_indices_final[index]]),
                ]
            )
        mismatch_mask[row, col] = bool(depth_error_flat[index] > threshold_m)

    region_mask, raw_regions = _label_connected_components(mismatch_mask)
    coverage_count = int(np.count_nonzero(coverage_mask))
    errors = depth_error[coverage_mask]
    stats = _stats(errors, threshold_m, coverage_count)
    catalog = _catalog_by_index(scene)
    regions = _region_reports(
        raw_regions,
        mismatch_mask,
        depth_error,
        target,
        target_source_object,
        catalog,
        threshold_m,
        min_region_pixels,
        direction_id=direction_id,
    )

    report = {
        "direction_id": direction_id,
        "source_view": source_camera["view_name"],
        "target_view": target_camera["view_name"],
        "source_camera_id": source_camera["camera_id"],
        "target_camera_id": target_camera["camera_id"],
        "threshold_m": round(float(threshold_m), 6),
        "depth_unit": "metre",
        "projected_source_pixels": int(np.count_nonzero(coverage)),
        "usable_comparison_pixels": coverage_count,
        "coverage_ratio": round(coverage_count / max(1, int(np.count_nonzero(source.valid_mask))), 6),
        "depth_error_statistics": stats,
        "region_count": len(regions),
        "regions": regions,
        "global_attribution": _global_attribution(
            mismatch_mask,
            target,
            target_source_object,
            catalog,
        ),
        "artifacts": {
            "coverage_mask": f"{direction_id}_coverage_mask.npy",
            "depth_error_m": f"{direction_id}_depth_error_m.npy",
            "mismatch_mask": f"{direction_id}_mismatch_mask.npy",
            "region_mask": f"{direction_id}_region_mask.npy",
            "target_source_object_id": f"{direction_id}_target_source_object_id.npy",
        },
    }
    return DirectionConsistency(
        report=report,
        mismatch_mask=mismatch_mask,
        region_mask=region_mask,
        coverage_mask=coverage_mask,
        target_source_object=target_source_object,
        depth_error=depth_error,
    )


def backproject_pixels(
    rows: np.ndarray,
    cols: np.ndarray,
    depth_z: np.ndarray,
    camera: dict[str, Any],
) -> np.ndarray:
    fx = float(camera["intrinsics"]["fx"])
    fy = float(camera["intrinsics"]["fy"])
    cx = float(camera["intrinsics"]["cx"])
    cy = float(camera["intrinsics"]["cy"])
    eye = _vec(camera["eye_world"])
    right = _vec(camera["basis_world"]["right"])
    down = _vec(camera["basis_world"]["down"])
    forward = _vec(camera["basis_world"]["forward"])
    x_cam = ((cols.astype(np.float64) + 0.5 - cx) / fx) * depth_z
    y_cam = ((rows.astype(np.float64) + 0.5 - cy) / fy) * depth_z
    world = (
        eye[None, :]
        + x_cam[:, None] * right[None, :]
        + y_cam[:, None] * down[None, :]
        + depth_z[:, None] * forward[None, :]
    )
    return world


def project_world_points(
    world: np.ndarray,
    camera: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    fx = float(camera["intrinsics"]["fx"])
    fy = float(camera["intrinsics"]["fy"])
    cx = float(camera["intrinsics"]["cx"])
    cy = float(camera["intrinsics"]["cy"])
    eye = _vec(camera["eye_world"])
    right = _vec(camera["basis_world"]["right"])
    down = _vec(camera["basis_world"]["down"])
    forward = _vec(camera["basis_world"]["forward"])
    relative = world - eye[None, :]
    x_cam = relative @ right
    y_cam = relative @ down
    z_cam = relative @ forward
    near = float(camera["clip"]["near_m"])
    far = float(camera["clip"]["far_m"])
    front = (z_cam >= near) & (z_cam <= far)
    safe_z = np.where(front, z_cam, 1.0)
    u = fx * x_cam / safe_z + cx
    v = fy * y_cam / safe_z + cy
    rows = np.floor(v).astype(np.int64)
    cols = np.floor(u).astype(np.int64)
    return rows, cols, z_cam, front


def _label_connected_components(mask: np.ndarray) -> tuple[np.ndarray, list[dict[str, Any]]]:
    labels = np.zeros(mask.shape, dtype=np.int32)
    regions: list[dict[str, Any]] = []
    height, width = mask.shape
    label = 0
    for row in range(height):
        for col in range(width):
            if not mask[row, col] or labels[row, col] != 0:
                continue
            label += 1
            stack = [(row, col)]
            labels[row, col] = label
            pixels = []
            while stack:
                current_row, current_col = stack.pop()
                pixels.append((current_row, current_col))
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nr, nc = current_row + dr, current_col + dc
                    if 0 <= nr < height and 0 <= nc < width and mask[nr, nc] and labels[nr, nc] == 0:
                        labels[nr, nc] = label
                        stack.append((nr, nc))
            rows = [item[0] for item in pixels]
            cols = [item[1] for item in pixels]
            regions.append(
                {
                    "component_label": label,
                    "pixel_count": len(pixels),
                    "row_min": min(rows),
                    "row_max": max(rows),
                    "col_min": min(cols),
                    "col_max": max(cols),
                    "centroid_row": float(sum(rows) / len(rows)),
                    "centroid_col": float(sum(cols) / len(cols)),
                    "rows": np.asarray(rows, dtype=np.int32),
                    "cols": np.asarray(cols, dtype=np.int32),
                }
            )
    return labels, regions


def _region_reports(
    raw_regions: list[dict[str, Any]],
    mismatch_mask: np.ndarray,
    depth_error: np.ndarray,
    target: RenderOutput,
    target_source_object: np.ndarray,
    catalog: dict[int, dict[str, Any]],
    threshold_m: float,
    min_region_pixels: int,
    *,
    direction_id: str,
) -> list[dict[str, Any]]:
    kept = [region for region in raw_regions if region["pixel_count"] >= min_region_pixels]
    reports: list[dict[str, Any]] = []
    for index, region in enumerate(sorted(kept, key=lambda item: (item["row_min"], item["col_min"])), start=1):
        rows = region["rows"]
        cols = region["cols"]
        errors = depth_error[rows, cols].astype(np.float64)
        target_objects = target.object_id[rows, cols].astype(np.int64)
        source_objects = target_source_object[rows, cols].astype(np.int64)
        target_attr = _attribution_counts(target_objects, catalog)
        source_attr = _attribution_counts(source_objects, catalog)
        dominant = (
            target_attr[0]
            if target_attr
            else {
                "object_index": -1,
                "object_id": "BACKGROUND",
                "element_id": None,
                "category": "background",
                "label": "背景/未命中",
                "pixel_count": int(region["pixel_count"]),
            }
        )
        reports.append(
            {
                "region_id": f"{direction_id}-REG{index:03d}",
                "component_label": int(region["component_label"]),
                "pixel_count": int(region["pixel_count"]),
                "bbox_target_pixels": {
                    "x": int(region["col_min"]),
                    "y": int(region["row_min"]),
                    "width": int(region["col_max"] - region["col_min"] + 1),
                    "height": int(region["row_max"] - region["row_min"] + 1),
                },
                "centroid_target_pixels": {
                    "x": round(float(region["centroid_col"]), 3),
                    "y": round(float(region["centroid_row"]), 3),
                },
                "depth_error_m": {
                    "mean": round(float(errors.mean()), 6),
                    "median": round(float(np.median(errors)), 6),
                    "max": round(float(errors.max()), 6),
                    "p95": round(float(np.percentile(errors, 95)), 6),
                },
                "threshold_m": round(float(threshold_m), 6),
                "attributed_target_objects": target_attr,
                "attributed_source_objects": source_attr,
                "dominant_target_object": dominant,
                "attribution_rule": (
                    "target 物体来自目标深度物体的 object_id；source 物体来自源像素 object_id；"
                    "dominant 为像素计数最高的 target 物体。"
                ),
            }
        )
    return reports


def _attribution_counts(
    object_indices: np.ndarray,
    catalog: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    values, counts = np.unique(object_indices, return_counts=True)
    items = []
    for value, count in zip(values, counts):
        index = int(value)
        info = catalog.get(
            index,
            {
                "object_index": index,
                "object_id": "BACKGROUND" if index < 0 else f"UNKNOWN-{index}",
                "element_id": None,
                "category": "background" if index < 0 else "unknown",
                "label": "背景/未命中" if index < 0 else f"未知对象 {index}",
            },
        )
        items.append({**info, "pixel_count": int(count)})
    items.sort(key=lambda item: (-int(item["pixel_count"]), int(item["object_index"])))
    return items


def _global_attribution(
    mismatch_mask: np.ndarray,
    target: RenderOutput,
    target_source_object: np.ndarray,
    catalog: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    rows, cols = np.nonzero(mismatch_mask)
    target_ids = target.object_id[rows, cols]
    source_ids = target_source_object[rows, cols]
    return {
        "target_objects": _attribution_counts(target_ids, catalog),
        "source_objects": _attribution_counts(source_ids, catalog),
    }


def _stats(errors: np.ndarray, threshold: float, coverage_count: int) -> dict[str, Any]:
    if errors.size == 0:
        return {
            "sample_count": 0,
            "mean_abs_m": None,
            "median_abs_m": None,
            "p95_abs_m": None,
            "max_abs_m": None,
            "over_threshold_count": 0,
            "over_threshold_ratio": 0.0,
            "distribution_m": {},
        }
    abs_errors = np.abs(errors.astype(np.float64))
    over = int(np.count_nonzero(abs_errors > threshold))
    return {
        "sample_count": int(errors.size),
        "mean_abs_m": round(float(abs_errors.mean()), 6),
        "median_abs_m": round(float(np.median(abs_errors)), 6),
        "p95_abs_m": round(float(np.percentile(abs_errors, 95)), 6),
        "max_abs_m": round(float(abs_errors.max()), 6),
        "over_threshold_count": over,
        "over_threshold_ratio": round(over / max(1, int(errors.size)), 6),
        "distribution_m": {
            f"p{percentile:02d}": round(float(np.percentile(abs_errors, percentile)), 6)
            for percentile in (5, 25, 50, 75, 95, 99)
        },
        "coverage_pixels": int(coverage_count),
    }


def _combine_direction_stats(direction_reports: list[dict[str, Any]]) -> dict[str, Any]:
    total = sum(int(item["usable_comparison_pixels"]) for item in direction_reports)
    over = sum(int(item["depth_error_statistics"]["over_threshold_count"]) for item in direction_reports)
    maxima = [
        item["depth_error_statistics"]["max_abs_m"]
        for item in direction_reports
        if item["depth_error_statistics"]["max_abs_m"] is not None
    ]
    means = [
        item["depth_error_statistics"]["mean_abs_m"]
        for item in direction_reports
        if item["depth_error_statistics"]["mean_abs_m"] is not None
    ]
    return {
        "directional_count": len(direction_reports),
        "usable_comparison_pixels": int(total),
        "over_threshold_count": int(over),
        "over_threshold_ratio": round(over / max(1, total), 6),
        "max_abs_m_across_directions": round(max(maxima), 6) if maxima else None,
        "mean_direction_mean_abs_m": round(float(np.mean(means)), 6) if means else None,
        "regions": sum(int(item["region_count"]) for item in direction_reports),
    }


def _summary_from_pairs(pair_reports: list[dict[str, Any]], threshold: float) -> dict[str, Any]:
    total = sum(int(pair["combined"]["usable_comparison_pixels"]) for pair in pair_reports)
    over = sum(int(pair["combined"]["over_threshold_count"]) for pair in pair_reports)
    return {
        "pair_count": len(pair_reports),
        "usable_comparison_pixels": int(total),
        "over_threshold_count": int(over),
        "over_threshold_ratio": round(over / max(1, total), 6),
        "region_count": sum(int(pair["combined"]["regions"]) for pair in pair_reports),
        "threshold_m": round(float(threshold), 6),
    }


def compare_multiview_masks(
    left: dict[str, np.ndarray],
    right: dict[str, np.ndarray],
) -> dict[str, Any]:
    per_direction = []
    all_intersection = 0
    all_union = 0
    for direction_id in sorted(set(left) & set(right)):
        a = np.asarray(left[direction_id], dtype=bool)
        b = np.asarray(right[direction_id], dtype=bool)
        intersection = int(np.count_nonzero(a & b))
        union = int(np.count_nonzero(a | b))
        all_intersection += intersection
        all_union += union
        per_direction.append(
            {
                "direction_id": direction_id,
                "left_pixels": int(np.count_nonzero(a)),
                "right_pixels": int(np.count_nonzero(b)),
                "intersection_pixels": intersection,
                "union_pixels": union,
                "iou": round(intersection / max(1, union), 6),
                "counts_match": int(np.count_nonzero(a)) == int(np.count_nonzero(b)),
                "regions_consistent": intersection == int(np.count_nonzero(a)) == int(np.count_nonzero(b)),
            }
        )
    missing = sorted(set(left) ^ set(right))
    return {
        "directions": per_direction,
        "missing_direction_ids": missing,
        "aggregate_iou": round(all_intersection / max(1, all_union), 6),
        "consistent": not missing
        and all(item["regions_consistent"] for item in per_direction)
        and len(per_direction) == len(left),
    }


def _catalog_by_index(scene: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(item["object_index"]): dict(item) for item in scene["objects"]}


def _vec(value: dict[str, float]) -> np.ndarray:
    return np.asarray([value["x"], value["y"], value["z"]], dtype=np.float64)

