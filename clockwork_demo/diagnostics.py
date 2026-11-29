from __future__ import annotations

import copy
from pathlib import Path
from typing import Any


def build_diagnostics(
    result: dict[str, Any],
    *,
    result_sha256: str,
    project_path: str,
    revisions_path: str,
) -> dict[str, Any]:
    train = result["train_analysis"]
    escape_axis = result["escapement_model"]["axis_id"]
    timekeeping_axis = _timekeeping_axis(result)
    segments: list[dict[str, Any]] = []
    for segment in result["segments"]:
        axes: dict[str, Any] = {}
        for axis_id, train_axis in train["axes"].items():
            segment_axis = segment["axes"][axis_id]
            axis_view: dict[str, Any] = {
                "label": train_axis["label"],
                "cumulative_ratio": train_axis["cumulative_ratio"],
                "absolute_cumulative_ratio": train_axis[
                    "absolute_cumulative_ratio"
                ],
                "speed_rpm": segment_axis["speed_rpm"],
                "direction_sign": segment_axis["direction_sign"],
                "motion_direction": segment_axis["motion_direction"],
                "angle_before_deg": segment_axis["angle_before_deg"],
                "angle_after_deg": segment_axis["angle_after_deg"],
                "hand_angles_deg": copy.deepcopy(
                    segment_axis["hand_angles_deg"]
                ),
                "release_records": (
                    copy.deepcopy(segment["release_records"])
                    if axis_id == escape_axis
                    else []
                ),
                "cause_allocation": (
                    copy.deepcopy(segment["deviation"])
                    if axis_id == timekeeping_axis
                    else None
                ),
            }
            axes[axis_id] = axis_view
        segments.append(
            {
                "segment_id": segment["segment_id"],
                "sequence": segment["sequence"],
                "label": segment["label"],
                "start_s": segment["start_s"],
                "end_s": segment["end_s"],
                "duration_s": segment["duration_s"],
                "running": segment["state"]["running"],
                "mainspring_turns": segment["state"]["mainspring_turns"],
                "oscillation_enabled": segment["state"][
                    "oscillation_enabled"
                ],
                "release_count": segment["release_count"],
                "release_records": copy.deepcopy(segment["release_records"]),
                "cause_allocation": copy.deepcopy(segment["deviation"]),
                "result_origin": segment.get("result_origin"),
                "recomputed_axes": segment.get("recomputed_axes", []),
                "reused_axes": segment.get("reused_axes", []),
                "axes": axes,
                "deviation": copy.deepcopy(segment["deviation"]),
            }
        )
    return {
        "schema_version": "1.0",
        "project_id": result["project_id"],
        "project_name": result["project_name"],
        "source": {
            "project_file": project_path,
            "revisions_file": revisions_path,
            "result_sha256": result_sha256,
            "calculation_origin": (
                "direct projection of the merged inference result; "
                "no independent recomputation"
            ),
        },
        "units": copy.deepcopy(result["units"]),
        "train": {
            "axis_order": copy.deepcopy(train["axis_order"]),
            "axes": copy.deepcopy(train["axes"]),
            "meshes": copy.deepcopy(train["meshes"]),
            "ratio_mismatches": copy.deepcopy(train["ratio_mismatches"]),
            "escapement_design_comparison": copy.deepcopy(
                train["escapement_design_comparison"]
            ),
        },
        "escapement_model": copy.deepcopy(result["escapement_model"]),
        "revision_impact": copy.deepcopy(result.get("revision_impact")),
        "segments": segments,
    }


def write_diagnostics_text(
    diagnostics: dict[str, Any],
    path: str | Path,
) -> None:
    lines: list[str] = []
    lines.append("钟表轮系演示诊断")
    lines.append(
        f"工程: {diagnostics['project_id']} ({diagnostics['project_name']})"
    )
    lines.append(
        f"结果校验: sha256:{diagnostics['source']['result_sha256']}"
    )
    lines.append("")
    lines.append("轮系轴")
    for axis_id in diagnostics["train"]["axis_order"]:
        axis = diagnostics["train"]["axes"][axis_id]
        lines.append(
            f"  {axis_id}: ratio={axis['cumulative_ratio']:.12g}, "
            f"rpm={axis['speed_rpm']:.12g}, {axis['direction']}, "
            f"branch={axis['branch_id']}"
        )
    if diagnostics["train"]["ratio_mismatches"]:
        lines.append("")
        lines.append("齿轮比错配分支")
        for mismatch in diagnostics["train"]["ratio_mismatches"]:
            lines.append(
                f"  {mismatch['mesh_id']} ({mismatch['branch_id']}): "
                f"actual={mismatch['actual_ratio']:.12g}, "
                f"design={mismatch['design_ratio']:.12g}, "
                f"delta={mismatch['absolute_deviation']:.12g}"
            )
    impact = diagnostics.get("revision_impact") or {}
    if impact:
        affected = impact.get("affected", {})
        lines.append("")
        lines.append(
            "修订影响: axes="
            + ",".join(affected.get("axes", []))
            + "; branches="
            + ",".join(affected.get("branches", []))
            + "; segments="
            + ",".join(affected.get("segments", []))
        )
    lines.append("")
    for segment in diagnostics["segments"]:
        lines.append(
            f"[{segment['segment_id']}] {segment['label']} "
            f"t={segment['start_s']:.6g}..{segment['end_s']:.6g}s "
            f"running={segment['running']} releases={segment['release_count']}"
        )
        for axis_id in diagnostics["train"]["axis_order"]:
            axis = segment["axes"][axis_id]
            lines.append(
                f"  {axis_id}: ratio={axis['cumulative_ratio']:.12g}, "
                f"rpm={axis['speed_rpm']:.12g}, {axis['motion_direction']}, "
                f"angle={axis['angle_after_deg']:.12g}deg"
            )
            if axis["hand_angles_deg"]:
                hands = ", ".join(
                    f"{hand_id}={angle:.12g}deg"
                    for hand_id, angle in axis["hand_angles_deg"].items()
                )
                lines.append(f"    hands: {hands}")
            if axis["release_records"]:
                lines.append(
                    f"    releases: {len(axis['release_records'])} "
                    f"(step={axis['release_records'][0]['wheel_step_deg']}deg)"
                )
            cause = axis.get("cause_allocation")
            if cause and cause.get("is_deviation_segment"):
                ranking = " > ".join(
                    f"{item['rank']}:{item['label']}"
                    f"({item['amount_deg']:.6g}deg)"
                    for item in cause["cause_ranking"]
                )
                lines.append(
                    f"    deviation: {cause['observable_deviation_deg']:.6g}deg; "
                    f"{ranking}; closure_error="
                    f"{cause['closure_error_deg']:.3g}deg"
                )
        lines.append("")
    Path(path).write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def filter_diagnostics(
    diagnostics: dict[str, Any],
    *,
    segment_id: str | None = None,
    axis_id: str | None = None,
) -> dict[str, Any]:
    if segment_id is not None and segment_id not in {
        segment["segment_id"] for segment in diagnostics["segments"]
    }:
        raise KeyError(f"未知演示段: {segment_id}")
    if axis_id is not None and axis_id not in diagnostics["train"]["axes"]:
        raise KeyError(f"未知轴: {axis_id}")
    selected_segments: list[dict[str, Any]] = []
    for segment in diagnostics["segments"]:
        if segment_id is not None and segment["segment_id"] != segment_id:
            continue
        if axis_id is None:
            selected_segments.append(copy.deepcopy(segment))
            continue
        axis_view = segment["axes"][axis_id]
        selected_segments.append(
            {
                "segment_id": segment["segment_id"],
                "sequence": segment["sequence"],
                "label": segment["label"],
                "start_s": segment["start_s"],
                "end_s": segment["end_s"],
                "duration_s": segment["duration_s"],
                "running": segment["running"],
                "mainspring_turns": segment["mainspring_turns"],
                "oscillation_enabled": segment["oscillation_enabled"],
                "release_count": segment["release_count"],
                "release_records": copy.deepcopy(
                    segment.get("release_records", [])
                ),
                "cause_allocation": copy.deepcopy(segment["deviation"]),
                "result_origin": segment.get("result_origin"),
                "recomputed_axes": segment.get("recomputed_axes", []),
                "reused_axes": segment.get("reused_axes", []),
                "axis": copy.deepcopy(axis_view),
            }
        )
    return {
        "schema_version": diagnostics["schema_version"],
        "project_id": diagnostics["project_id"],
        "project_name": diagnostics["project_name"],
        "source": copy.deepcopy(diagnostics["source"]),
        "filter": {
            "segment_id": segment_id,
            "axis_id": axis_id,
        },
        "train_axis": (
            copy.deepcopy(diagnostics["train"]["axes"][axis_id])
            if axis_id is not None
            else None
        ),
        "segments": selected_segments,
    }


def _timekeeping_axis(result: dict[str, Any]) -> str:
    configured = result.get("deviation_model", {}).get("timekeeping_axis_id")
    if configured:
        return configured
    return next(iter(result["train_analysis"]["axes"]), "__unknown__")
