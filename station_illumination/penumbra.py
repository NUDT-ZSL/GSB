from __future__ import annotations

from typing import Any

import numpy as np

from .lighting import SurfaceComputation, compute_surface
from .util import round_float


def _contiguous_groups(mask: np.ndarray) -> list[tuple[int, int]]:
    groups: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate(mask):
        if bool(value) and start is None:
            start = index
        elif not bool(value) and start is not None:
            groups.append((start, index - 1))
            start = None
    if start is not None:
        groups.append((start, len(mask) - 1))
    return groups


def _column_row_width(
    project: dict[str, Any],
    floor: SurfaceComputation,
    column: dict[str, Any],
) -> dict[str, Any]:
    config = project["analysis_config"]["penumbra"]
    low = float(config["partial_visibility_min"])
    high = float(config["partial_visibility_max"])
    search_half_width = float(config["column_search_half_width_m"])
    row_tolerance = float(config["row_tolerance_m"])
    column_x = float(column["center"][0])
    column_y = float(column["center"][1])
    row_centers = floor.y_min + (np.arange(floor.count_y, dtype=np.float64) + 0.5) * floor.cell_y
    candidate_rows = np.flatnonzero(np.abs(row_centers - column_y) <= row_tolerance + floor.cell_y)
    if candidate_rows.size == 0:
        candidate_rows = np.asarray([int(np.argmin(np.abs(row_centers - column_y)))], dtype=np.int64)
    row_index = int(candidate_rows[int(np.argmin(np.abs(row_centers[candidate_rows] - column_y)))])
    x_centers = floor.x_min + (np.arange(floor.count_x, dtype=np.float64) + 0.5) * floor.cell_x
    window = np.abs(x_centers - column_x) <= search_half_width
    nearest_light = min(
        project["lights"],
        key=lambda light: abs(float(light["center"][0]) - column_x),
    )
    visibility = floor.per_light_visibility_grid[str(nearest_light["id"])][row_index]
    partial = window & (visibility >= low) & (visibility <= high)
    groups = _contiguous_groups(partial)
    spans = [
        (end - start + 1) * floor.cell_x
        for start, end in groups
    ]
    widest_group = max(groups, key=lambda group: group[1] - group[0], default=None)
    width = float(max(spans)) if spans else 0.0
    return {
        "column_id": str(column["id"]),
        "nearest_light_id": str(nearest_light["id"]),
        "row_index": row_index,
        "row_y_m": round_float(row_centers[row_index]),
        "penumbra_width_m": round_float(width),
        "partial_cell_count": int(np.count_nonzero(partial)),
        "contiguous_groups": len(groups),
        "widest_group_x_m": (
            [
                round_float(x_centers[widest_group[0]] - floor.cell_x * 0.5),
                round_float(x_centers[widest_group[1]] + floor.cell_x * 0.5),
            ]
            if widest_group is not None
            else None
        ),
    }


def evaluate_penumbra(
    project: dict[str, Any],
    baseline_floor: SurfaceComputation,
    sample_count: int = 256,
) -> dict[str, Any]:
    config = project["analysis_config"]["penumbra"]
    scales = [float(value) for value in config["scale_factors"]]
    assessments: list[dict[str, Any]] = []
    for scale in scales:
        factors = {str(light["id"]): scale for light in project["lights"]}
        floor = compute_surface(
            project,
            "floor",
            sample_count=sample_count,
            light_scale_factors=factors,
            include_error_estimates=False,
        )
        low = float(config["partial_visibility_min"])
        high = float(config["partial_visibility_max"])
        partial_faces = [
            face
            for face in floor.faces
            if low <= float(face["visibility_weight"]) <= high
        ]
        partial_area = float(sum(float(face["area_m2"]) for face in partial_faces))
        fully_blocked = sum(
            1 for face in floor.faces if face["visibility_state"] == "fully_occluded"
        )
        per_column = [
            _column_row_width(project, floor, column) for column in project["columns"]
        ]
        width = max(
            [float(item["penumbra_width_m"]) for item in per_column],
            default=0.0,
        )
        assessments.append(
            {
                "scale_factor": round_float(scale),
                "light_panel_sizes_m": [
                    [
                        round_float(float(light["size_u_m"]) * scale),
                        round_float(float(light["size_v_m"]) * scale),
                    ]
                    for light in project["lights"]
                ],
                "penumbra_width_m": round_float(width),
                "penumbra_area_m2": round_float(partial_area),
                "partial_face_count": len(partial_faces),
                "fully_occluded_face_count": fully_blocked,
                "per_column": per_column,
            }
        )
    trends = []
    all_wider = True
    all_narrower = True
    for first, second in zip(assessments, assessments[1:]):
        change = float(second["penumbra_width_m"]) - float(first["penumbra_width_m"])
        trends.append(
            {
                "from_scale": first["scale_factor"],
                "to_scale": second["scale_factor"],
                "width_change_m": round_float(change),
                "direction": (
                    "wider" if change > 0.0 else "narrower" if change < 0.0 else "unchanged"
                ),
            }
        )
        if change <= 0.0:
            all_wider = False
        if change >= 0.0:
            all_narrower = False
    if all_wider:
        trend_direction = "wider"
    elif all_narrower:
        trend_direction = "narrower"
    elif all(
        float(second["penumbra_width_m"]) >= float(first["penumbra_width_m"]) - 1.0e-9
        for first, second in zip(assessments, assessments[1:])
    ):
        trend_direction = "non_decreasing"
    else:
        trend_direction = "mixed"
    width_values = [float(item["penumbra_width_m"]) for item in assessments]
    return {
        "schema": "station-penumbra-assessment/v1",
        "metric_definition": {
            "width_definition": config["width_definition"],
            "partial_visibility_range": [
                config["partial_visibility_min"],
                config["partial_visibility_max"],
            ],
            "column_search_half_width_m": config["column_search_half_width_m"],
            "row_tolerance_m": config["row_tolerance_m"],
            "aggregate": config["aggregate"],
            "expected_direction": config["expected_direction"],
            "sample_count_per_light_for_all_scales": int(sample_count),
        },
        "assessments": assessments,
        "trends": trends,
        "widens_with_source_scale": all_wider,
        "non_decreasing_with_source_scale": all(
            float(second["penumbra_width_m"]) >= float(first["penumbra_width_m"]) - 1.0e-9
            for first, second in zip(assessments, assessments[1:])
        ),
        "metric_applied_consistently": True,
        "trend_direction": trend_direction,
        "verdict": (
            "按固定可见投影辐照度占比口径，面光源尺度序列 ["
            + ", ".join(f"{value:.2f}" for value in width_values)
            + f"] 对应的半影宽度呈{trend_direction}趋势。"
        ),
    }
