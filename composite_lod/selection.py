from __future__ import annotations

from typing import Any

import numpy as np

from .camera import Camera
from .lod import LayerLOD
from .sample import LayerMesh


def evaluate_layer_screen_errors(
    layer: LayerMesh,
    layer_lod: LayerLOD,
    camera: Camera,
    threshold_px: float,
    epsilon_px: float = 1e-9,
) -> dict[str, Any]:
    """Evaluate every LOD against the screen-space error threshold.

    A world-space certified error ``E`` projects to approximately
    ``E * focal_px / view_depth`` pixels. ``focal_px = height /
    (2 tan(fov_y/2))`` is the perspective projection scale at one world unit.
    The layer center is transformed into camera coordinates so the depth used
    here is the camera-axis depth, not merely the Euclidean eye-to-center
    distance.
    """
    center = layer.center.astype(np.float64)
    view_depth = camera.view_depth_at(center)
    camera_distance = float(np.linalg.norm(camera.position - center))
    projection_scale = camera.projection_scale_px_per_world(view_depth)

    level_rows: list[dict[str, Any]] = []
    for level in layer_lod.levels:
        screen_error = float(level.error_upper_bound * projection_scale)
        meets_threshold = bool(screen_error <= threshold_px + epsilon_px)
        level_rows.append(
            {
                "level": level.level,
                "stride": level.stride,
                "geometric_error_upper_bound": float(level.error_upper_bound),
                "configured_geometric_bound": float(level.configured_error_bound),
                "screen_error_px": screen_error,
                "threshold_px": float(threshold_px),
                "meets_threshold": meets_threshold,
                "triangle_count": level.triangle_count,
                "vertex_count": level.vertex_count,
            }
        )

    acceptable_levels = [row["level"] for row in level_rows if row["meets_threshold"]]
    if not acceptable_levels:
        raw_selected_level = 0
        selection_note = "fallback_to_highest_detail"
    else:
        # Level index 0 is the highest-detail mesh; larger indices are coarser.
        # Choose the coarsest acceptable level.
        raw_selected_level = max(acceptable_levels)
        selection_note = "coarsest_level_within_threshold"

    selected_row = next(row for row in level_rows if row["level"] == raw_selected_level)
    over_threshold_levels = [
        {"level": row["level"], "screen_error_px": row["screen_error_px"]}
        for row in level_rows
        if not row["meets_threshold"]
    ]
    return {
        "layer_id": layer.layer_id,
        "layer_name": layer.name,
        "threshold_px": float(threshold_px),
        "layer_center": [float(v) for v in center],
        "camera_distance_world": camera_distance,
        "view_depth_world": float(view_depth),
        "focal_px": float(camera.focal_px),
        "projection_scale_px_per_world": float(projection_scale),
        "depth_reference": "layer_center_camera_axis",
        "level_screen_errors": level_rows,
        "raw_selected_level": int(raw_selected_level),
        "raw_selected_screen_error_px": float(selected_row["screen_error_px"]),
        "selection_rule": selection_note,
        "over_threshold_candidate_levels": over_threshold_levels,
        "selected_level": int(raw_selected_level),
        "selected_screen_error_px": float(selected_row["screen_error_px"]),
        "damage_override": {
            "active": False,
            "marker_ids": [],
            "forced_level": 0,
            "coverage": [],
        },
        "selection_reason": "screen_threshold",
    }

def apply_damage_override(
    selection: dict[str, Any],
    marker_records: list[dict[str, Any]],
) -> dict[str, Any]:
    if not marker_records:
        return selection
    selection["damage_override"] = {
        "active": True,
        "marker_ids": [record["marker_id"] for record in marker_records],
        "forced_level": 0,
        "coverage": marker_records,
    }
    selection["selected_level"] = 0
    selection["selected_screen_error_px"] = 0.0
    selection["selection_reason"] = "damage_region_forced_highest_detail"
    return selection
