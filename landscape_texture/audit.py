from __future__ import annotations

from typing import Any

import numpy as np

from .cameras import project_atlas_points
from .reprojection import sample_bilinear
from .schema import DEFAULT_COLOR_THRESHOLD, DEFAULT_DENSITY_THRESHOLD, block_id

AUDIT_FRACTIONS = (0.15, 0.38, 0.50, 0.62, 0.85)


def build_seam_definitions(condition_set: dict[str, Any], tile_size: int) -> list[dict[str, Any]]:
    block_rows, block_cols = map(int, condition_set["block_grid"])
    ids = condition_set["block_ids"]
    seams: list[dict[str, Any]] = []

    for boundary in range(1, block_cols):
        x = boundary * tile_size
        for row in range(block_rows):
            left_index = row * block_cols + boundary - 1
            right_index = row * block_cols + boundary
            seams.append(
                {
                    "seam_key": f"V|{boundary:03d}|{row:03d}",
                    "seam_id": f"seam_V_b{boundary:03d}_r{row:03d}",
                    "kind": "tile_seam",
                    "orientation": "vertical",
                    "normal": [1.0, 0.0],
                    "atlas_segment": [[float(x), float(row * tile_size)], [float(x), float((row + 1) * tile_size)]],
                    "block_indices": [left_index, right_index],
                    "block_ids": [ids[left_index], ids[right_index]],
                }
            )

    for boundary in range(1, block_rows):
        y = boundary * tile_size
        for col in range(block_cols):
            top_index = (boundary - 1) * block_cols + col
            bottom_index = boundary * block_cols + col
            seams.append(
                {
                    "seam_key": f"H|{boundary:03d}|{col:03d}",
                    "seam_id": f"seam_H_b{boundary:03d}_c{col:03d}",
                    "kind": "tile_seam",
                    "orientation": "horizontal",
                    "normal": [0.0, 1.0],
                    "atlas_segment": [[float(col * tile_size), float(y)], [float((col + 1) * tile_size), float(y)]],
                    "block_indices": [top_index, bottom_index],
                    "block_ids": [ids[top_index], ids[bottom_index]],
                }
            )
    return seams


def _frame_boundary_checks(view_data: dict[str, Any], condition_set: dict[str, Any], tile_size: int) -> list[dict[str, Any]]:
    camera = view_data["camera"]
    width, height = int(camera["width"]), int(camera["height"])
    rgb = view_data["rgb_texture"]
    density = view_data["density"]
    homography = view_data["homography"]
    inverse = np.linalg.inv(homography)
    x_centers = np.arange(width, dtype=np.float64) + 0.5
    y_centers = np.arange(height, dtype=np.float64) + 0.5
    block_rows, block_cols = map(int, condition_set["block_grid"])

    edge_specs = [
        ("top", np.stack([x_centers, np.full(width, 0.5)], axis=1), np.stack([x_centers, np.full(width, 4.5)], axis=1)),
        ("bottom", np.stack([x_centers, np.full(width, height - 0.5)], axis=1), np.stack([x_centers, np.full(width, height - 4.5)], axis=1)),
        ("left", np.stack([np.full(height, 0.5), y_centers], axis=1), np.stack([np.full(height, 4.5), y_centers], axis=1)),
        ("right", np.stack([np.full(height, width - 0.5), y_centers], axis=1), np.stack([np.full(height, width - 4.5), y_centers], axis=1)),
    ]
    checks = []
    for edge_name, outer_points, inner_points in edge_specs:
        outer_rgb = sample_bilinear(rgb.astype(np.float64), outer_points[:, 0], outer_points[:, 1])
        inner_rgb = sample_bilinear(rgb.astype(np.float64), inner_points[:, 0], inner_points[:, 1])
        outer_density = sample_bilinear(density.astype(np.float64), outer_points[:, 0], outer_points[:, 1])
        inner_density = sample_bilinear(density.astype(np.float64), inner_points[:, 0], inner_points[:, 1])
        color_delta = float(np.mean(np.abs(outer_rgb - inner_rgb)))
        density_delta = float(np.mean(np.abs(outer_density - inner_density)))
        homogeneous = np.column_stack([outer_points[:, 0], outer_points[:, 1], np.ones(len(outer_points))])
        mapped = homogeneous @ inverse.T
        atlas_points = mapped[:, :2] / mapped[:, 2:3]
        valid = (atlas_points[:, 0] >= 0) & (atlas_points[:, 0] <= block_cols * tile_size) & (atlas_points[:, 1] >= 0) & (atlas_points[:, 1] <= block_rows * tile_size)
        block_indices = sorted(
            {
                int(np.clip(int(round(y / tile_size)), 0, block_rows - 1) * block_cols + np.clip(int(round(x / tile_size)), 0, block_cols - 1))
                for x, y in atlas_points[valid]
            }
        )
        checks.append(
            {
                "edge": edge_name,
                "color_delta_mean": color_delta,
                "density_delta_mean": density_delta,
                "texture_coverage": float(valid.mean()),
                "block_ids": [block_id(index, condition_set["block_grid"]) for index in block_indices],
                "note": "相机图像边界邻域梯度；用于核对裁切位置与涉及块，不作为跨块接缝超差。",
            }
        )
    return checks


def audit_view(
    view_data: dict[str, Any],
    condition_set: dict[str, Any],
    seams: list[dict[str, Any]],
    *,
    color_threshold: float = DEFAULT_COLOR_THRESHOLD,
    density_threshold: float = DEFAULT_DENSITY_THRESHOLD,
) -> dict[str, Any]:
    camera = view_data["camera"]
    view_id = str(camera["id"])
    width, height = int(camera["width"]), int(camera["height"])
    tile_size = int(condition_set.get("tile_size", 16))
    rgb = view_data["rgb_texture"]
    density = view_data["density"]
    homography = view_data["homography"]
    occlusion_mask = view_data.get("occlusion_mask")

    seam_count = len(seams)
    if seam_count == 0:
        valid_density = density[view_data["valid_mask"]] if np.any(view_data["valid_mask"]) else density.ravel()
        return {
            "view_id": view_id,
            "view_name": camera.get("name", view_id),
            "image_size": [width, height],
            "thresholds": {"color_delta": color_threshold, "density_delta": density_threshold},
            "stats": {
                "rgb_mean": [float(value) for value in rgb.reshape(-1, 3).mean(axis=0)],
                "texture_valid_fraction": float(view_data["valid_mask"].mean()),
                "density_mean_on_texture": float(valid_density.mean()),
                "occluded_fraction": float(occlusion_mask.mean()) if occlusion_mask is not None else 0.0,
            },
            "seam_count": 0,
            "in_frame_seam_count": 0,
            "violation_count": 0,
            "max_color_delta": 0.0,
            "max_density_delta": 0.0,
            "findings": [],
            "frame_boundary_checks": _frame_boundary_checks(view_data, condition_set, tile_size),
            "metrics": [],
        }
    fractions = np.asarray(AUDIT_FRACTIONS, dtype=np.float64)
    start = np.asarray([seam["atlas_segment"][0] for seam in seams], dtype=np.float64)
    end = np.asarray([seam["atlas_segment"][1] for seam in seams], dtype=np.float64)
    normals = np.asarray([seam["normal"] for seam in seams], dtype=np.float64)
    probe_distance = max(1.0, tile_size * 0.125)

    centerline = start[:, None, :] * (1.0 - fractions[None, :, None]) + end[:, None, :] * fractions[None, :, None]
    probe_points = []
    for sign in (-1.0, 1.0):
        probe_points.append(centerline + sign * probe_distance * normals[:, None, :])
    probes = np.stack(probe_points, axis=2)  # S, F, side, XY
    probe_camera = project_atlas_points(homography, probes.reshape(-1, 2)).reshape(seam_count, len(fractions), 2, 2)

    probe_rgb = sample_bilinear(rgb.astype(np.float64), probe_camera[..., 0], probe_camera[..., 1])
    probe_density = sample_bilinear(density.astype(np.float64), probe_camera[..., 0], probe_camera[..., 1])
    color_per_fraction = np.mean(np.abs(probe_rgb[..., 0, :] - probe_rgb[..., 1, :]), axis=-1)
    density_per_fraction = np.abs(probe_density[..., 0] - probe_density[..., 1])
    color_deltas = color_per_fraction.mean(axis=1)
    density_deltas = density_per_fraction.mean(axis=1)

    mid_atlas = 0.5 * (start + end)
    mid_camera = project_atlas_points(homography, mid_atlas)
    segment_endpoints = np.stack([start, end], axis=1).reshape(-1, 2)
    segment_camera = project_atlas_points(homography, segment_endpoints).reshape(seam_count, 2, 2)

    probe_in_frame = (
        (probe_camera[..., 0] >= 0.0)
        & (probe_camera[..., 0] <= width)
        & (probe_camera[..., 1] >= 0.0)
        & (probe_camera[..., 1] <= height)
    )
    visible_fraction = probe_in_frame.mean(axis=(1, 2))
    mid_in_frame = (mid_camera[:, 0] >= 0) & (mid_camera[:, 0] <= width) & (mid_camera[:, 1] >= 0) & (mid_camera[:, 1] <= height)

    occlusion_scores = np.zeros(seam_count, dtype=np.float64)
    if occlusion_mask is not None and np.any(occlusion_mask):
        occlusion_scores = sample_bilinear(occlusion_mask.astype(np.uint8), mid_camera[:, 0], mid_camera[:, 1]).astype(np.float64)

    metrics: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    for index, seam in enumerate(seams):
        color_delta = float(color_deltas[index])
        density_delta = float(density_deltas[index])
        in_frame = bool(mid_in_frame[index] and visible_fraction[index] >= 0.5)
        occluded = bool(occlusion_scores[index] > 0.5)
        over_color = bool(color_delta >= color_threshold)
        over_density = bool(density_delta >= density_threshold)
        violation = bool(in_frame and (over_color or over_density))
        record = {
            "seam_id": seam["seam_id"],
            "seam_key": seam["seam_key"],
            "view_id": view_id,
            "kind": seam["kind"],
            "orientation": seam["orientation"],
            "position": {
                "atlas_midpoint": [float(mid_atlas[index, 0]), float(mid_atlas[index, 1])],
                "camera_midpoint": [float(mid_camera[index, 0]), float(mid_camera[index, 1])],
            },
            "segment": {
                "atlas": seam["atlas_segment"],
                "camera": [[float(segment_camera[index, 0, 0]), float(segment_camera[index, 0, 1])], [float(segment_camera[index, 1, 0]), float(segment_camera[index, 1, 1])]],
            },
            "color_delta": color_delta,
            "density_delta": density_delta,
            "thresholds": {"color_delta": color_threshold, "density_delta": density_threshold},
            "over_color": over_color,
            "over_density": over_density,
            "in_frame": in_frame,
            "visible_probe_fraction": float(visible_fraction[index]),
            "occluded": occluded,
            "occlusion_score": float(occlusion_scores[index]),
            "block_indices": seam["block_indices"],
            "block_ids": seam["block_ids"],
            "violation": violation,
        }
        metrics.append(record)
        if violation:
            findings.append(record)

    findings.sort(key=lambda item: (max(item["color_delta"] / color_threshold, item["density_delta"] / density_threshold), item["color_delta"]), reverse=True)
    valid_density = density[view_data["valid_mask"]] if np.any(view_data["valid_mask"]) else density.ravel()
    frame_checks = _frame_boundary_checks(view_data, condition_set, tile_size)
    return {
        "view_id": view_id,
        "view_name": camera.get("name", view_id),
        "image_size": [width, height],
        "thresholds": {"color_delta": color_threshold, "density_delta": density_threshold},
        "stats": {
            "rgb_mean": [float(value) for value in rgb.reshape(-1, 3).mean(axis=0)],
            "texture_valid_fraction": float(view_data["valid_mask"].mean()),
            "density_mean_on_texture": float(valid_density.mean()),
            "occluded_fraction": float(occlusion_mask.mean()) if occlusion_mask is not None else 0.0,
        },
        "seam_count": seam_count,
        "in_frame_seam_count": int(sum(1 for item in metrics if item["in_frame"])),
        "violation_count": len(findings),
        "max_color_delta": float(max((item["color_delta"] for item in metrics if item["in_frame"]), default=0.0)),
        "max_density_delta": float(max((item["density_delta"] for item in metrics if item["in_frame"]), default=0.0)),
        "findings": findings,
        "frame_boundary_checks": frame_checks,
        "metrics": metrics,
    }


def audit_all_views(
    condition_set: dict[str, Any],
    views: dict[str, dict[str, Any]],
    *,
    color_threshold: float = DEFAULT_COLOR_THRESHOLD,
    density_threshold: float = DEFAULT_DENSITY_THRESHOLD,
) -> dict[str, Any]:
    tile_size = int(condition_set.get("tile_size", 16))
    seams = build_seam_definitions(condition_set, tile_size)
    view_reports = []
    metrics_by_view: dict[str, list[dict[str, Any]]] = {}
    for view_id, view_data in views.items():
        report = audit_view(
            view_data,
            condition_set,
            seams,
            color_threshold=color_threshold,
            density_threshold=density_threshold,
        )
        metrics_by_view[view_id] = report.pop("metrics")
        view_reports.append(report)

    seam_lookup: dict[str, dict[str, dict[str, Any]]] = {}
    for view_id, metrics in metrics_by_view.items():
        for metric in metrics:
            seam_lookup.setdefault(metric["seam_key"], {})[view_id] = metric
    cross_rows = []
    for seam_key, by_view in seam_lookup.items():
        visible = {view_id: metric for view_id, metric in by_view.items() if metric["in_frame"]}
        if len(visible) < 2:
            continue
        color_values = {view_id: metric["color_delta"] for view_id, metric in visible.items()}
        density_values = {view_id: metric["density_delta"] for view_id, metric in visible.items()}
        cross_rows.append(
            {
                "seam_key": seam_key,
                "block_ids": next(iter(visible.values()))["block_ids"],
                "color_delta_by_view": color_values,
                "density_delta_by_view": density_values,
                "color_spread": float(max(color_values.values()) - min(color_values.values())),
                "density_spread": float(max(density_values.values()) - min(density_values.values())),
            }
        )
    cross_rows.sort(key=lambda row: max(row["color_spread"] / DEFAULT_COLOR_THRESHOLD, row["density_spread"] / DEFAULT_DENSITY_THRESHOLD), reverse=True)
    total_violations = sum(report["violation_count"] for report in view_reports)
    return {
        "format": "garden-texture-consistency-report/v1",
        "scheme_id": condition_set["scheme_id"],
        "seed": condition_set["seed"],
        "thresholds": {"color_delta": color_threshold, "density_delta": density_threshold},
        "seam_definition_count": len(seams),
        "total_violations": total_violations,
        "passed": total_violations == 0,
        "views": view_reports,
        "cross_view_summary": {
            "matched_seam_count": len(cross_rows),
            "max_color_spread": float(max((row["color_spread"] for row in cross_rows), default=0.0)),
            "max_density_spread": float(max((row["density_spread"] for row in cross_rows), default=0.0)),
            "worst_seams": cross_rows[:30],
        },
        "seam_metrics_by_view": metrics_by_view,
    }
