from __future__ import annotations

import math
from typing import Any


def compare_views(
    local_view: dict[str, Any],
    full_view: dict[str, Any],
    *,
    tolerance: float = 1.0e-8,
) -> dict[str, Any]:
    mismatches: list[dict[str, Any]] = []
    full_by_id = {
        segment["segment_id"]: segment for segment in full_view["segments"]
    }
    local_ids = [segment["segment_id"] for segment in local_view["segments"]]
    full_ids = [segment["segment_id"] for segment in full_view["segments"]]
    if local_ids != full_ids:
        mismatches.append(
            {
                "segment_id": _first_differing_id(local_ids, full_ids),
                "segment_sequence": None,
                "axis_id": "__segment__",
                "path": "segments",
                "local": local_ids,
                "full": full_ids,
            }
        )

    expected_axes = set(full_view["train_analysis"]["axes"])
    timekeeping_axis = full_view.get("deviation_model", {}).get(
        "timekeeping_axis_id"
    )
    if timekeeping_axis is None:
        timekeeping_axis = full_view["timeline"]["initial_state"].get(
            "timekeeping_axis_id"
        )
    if timekeeping_axis is None:
        timekeeping_axis = _find_timekeeping_axis(full_view)
    escape_axis = full_view["escapement_model"]["axis_id"]
    compared_cells = 0

    for local_segment in local_view["segments"]:
        segment_id = local_segment["segment_id"]
        full_segment = full_by_id.get(segment_id)
        if full_segment is None:
            mismatches.append(
                {
                    "segment_id": segment_id,
                    "segment_sequence": local_segment.get("sequence"),
                    "axis_id": "__segment__",
                    "path": f"segments[{segment_id}]",
                    "local": "present",
                    "full": "missing",
                }
            )
            continue
        sequence = local_segment.get("sequence")
        for axis_id in sorted(expected_axes):
            local_axis = local_segment.get("axes", {}).get(axis_id)
            full_axis = full_segment.get("axes", {}).get(axis_id)
            compared_cells += 1
            if local_axis is None or full_axis is None:
                mismatches.append(
                    {
                        "segment_id": segment_id,
                        "segment_sequence": sequence,
                        "axis_id": axis_id,
                        "path": f"segments[{segment_id}].axes[{axis_id}]",
                        "local": local_axis,
                        "full": full_axis,
                    }
                )
                continue
            for field in (
                "speed_rpm",
                "direction_sign",
                "motion_direction",
                "angle_before_deg",
                "angle_after_deg",
                "hand_angles_deg",
            ):
                compared_cells += 1
                _compare_value(
                    local_axis.get(field),
                    full_axis.get(field),
                    relative_path=f"segments[{segment_id}].axes[{axis_id}].{field}",
                    segment_id=segment_id,
                    segment_sequence=sequence,
                    axis_id=axis_id,
                    mismatches=mismatches,
                    tolerance=tolerance,
                )

        compared_cells += 5
        for field in (
            "running",
            "mainspring_turns",
            "power_available",
            "oscillation_enabled",
            "oscillator_phase_end_deg",
        ):
            _compare_value(
                local_segment.get("state", {}).get(field),
                full_segment.get("state", {}).get(field),
                relative_path=f"segments[{segment_id}].state.{field}",
                segment_id=segment_id,
                segment_sequence=sequence,
                axis_id=escape_axis,
                mismatches=mismatches,
                tolerance=tolerance,
            )
        _compare_value(
            local_segment.get("release_count"),
            full_segment.get("release_count"),
            relative_path=f"segments[{segment_id}].release_count",
            segment_id=segment_id,
            segment_sequence=sequence,
            axis_id=escape_axis,
            mismatches=mismatches,
            tolerance=tolerance,
        )
        compared_cells += 1
        _compare_value(
            local_segment.get("active_run_duration_s"),
            full_segment.get("active_run_duration_s"),
            relative_path=(
                f"segments[{segment_id}].active_run_duration_s"
            ),
            segment_id=segment_id,
            segment_sequence=sequence,
            axis_id=escape_axis,
            mismatches=mismatches,
            tolerance=tolerance,
        )
        compared_cells += 1
        _compare_value(
            local_segment.get("release_records"),
            full_segment.get("release_records"),
            relative_path=f"segments[{segment_id}].release_records",
            segment_id=segment_id,
            segment_sequence=sequence,
            axis_id=escape_axis,
            mismatches=mismatches,
            tolerance=tolerance,
        )
        compared_cells += 1
        _compare_value(
            local_segment.get("deviation"),
            full_segment.get("deviation"),
            relative_path=f"segments[{segment_id}].deviation",
            segment_id=segment_id,
            segment_sequence=sequence,
            axis_id=timekeeping_axis,
            mismatches=mismatches,
            tolerance=tolerance,
        )
        compared_cells += 1

    mismatches.sort(
        key=lambda item: (
            item["segment_sequence"]
            if item["segment_sequence"] is not None
            else -1,
            item["axis_id"],
            item["path"],
        )
    )
    first = mismatches[0] if mismatches else None
    return {
        "consistent": not mismatches,
        "release_approved": not mismatches,
        "conclusion": "PASS" if not mismatches else "FAIL",
        "tolerance": tolerance,
        "compared_segment_count": len(local_view["segments"]),
        "compared_axis_cells": compared_cells,
        "first_mismatch": first,
        "mismatches": mismatches,
        "summary": (
            "局部重算合并视图与全量重算逐段逐轴一致，可放行"
            if not mismatches
            else (
                f"首个不一致: 演示段 {first['segment_id']} / 轴 "
                f"{first['axis_id']} / {first['path']}"
            )
        ),
    }


def _compare_value(
    local: Any,
    full: Any,
    *,
    relative_path: str,
    segment_id: str,
    segment_sequence: int | None,
    axis_id: str,
    mismatches: list[dict[str, Any]],
    tolerance: float,
) -> None:
    if isinstance(local, dict) and isinstance(full, dict):
        for key in sorted(set(local) | set(full)):
            _compare_value(
                local.get(key),
                full.get(key),
                relative_path=f"{relative_path}.{key}",
                segment_id=segment_id,
                segment_sequence=segment_sequence,
                axis_id=axis_id,
                mismatches=mismatches,
                tolerance=tolerance,
            )
        return
    if isinstance(local, list) and isinstance(full, list):
        if len(local) != len(full):
            mismatches.append(
                {
                    "segment_id": segment_id,
                    "segment_sequence": segment_sequence,
                    "axis_id": axis_id,
                    "path": f"{relative_path}.length",
                    "local": len(local),
                    "full": len(full),
                }
            )
        for index in range(min(len(local), len(full))):
            _compare_value(
                local[index],
                full[index],
                relative_path=f"{relative_path}[{index}]",
                segment_id=segment_id,
                segment_sequence=segment_sequence,
                axis_id=axis_id,
                mismatches=mismatches,
                tolerance=tolerance,
            )
        return
    if isinstance(local, bool) or isinstance(full, bool):
        equal = local is full
    elif isinstance(local, (int, float)) and isinstance(full, (int, float)):
        equal = math.isclose(
            float(local),
            float(full),
            rel_tol=tolerance,
            abs_tol=tolerance,
        )
    else:
        equal = local == full
    if not equal:
        mismatches.append(
            {
                "segment_id": segment_id,
                "segment_sequence": segment_sequence,
                "axis_id": axis_id,
                "path": relative_path,
                "local": local,
                "full": full,
            }
        )


def _find_timekeeping_axis(view: dict[str, Any]) -> str:
    for segment in view.get("segments", []):
        for axis_id, axis in segment.get("axes", {}).items():
            if axis.get("hand_angles_deg"):
                return axis_id
    return next(iter(view["train_analysis"]["axes"]), "__unknown__")


def _first_differing_id(left: list[str], right: list[str]) -> str:
    for index in range(min(len(left), len(right))):
        if left[index] != right[index]:
            return left[index]
    if len(left) > len(right):
        return left[len(right)]
    if len(right) > len(left):
        return right[len(left)]
    return "__segments__"
