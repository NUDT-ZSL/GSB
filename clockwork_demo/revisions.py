from __future__ import annotations

import copy
import math
from typing import Any

from .model import Project, RevisionSet
from .train import solve_train


def compute_revision_impact(
    baseline_project: Project,
    revised_project: Project,
    revision_set: RevisionSet,
    baseline_run: dict[str, Any],
    revised_full_run: dict[str, Any],
) -> dict[str, Any]:
    baseline_train = solve_train(baseline_project)
    revised_train = solve_train(revised_project)
    changed_gear_ids = sorted(
        {
            change.target_id
            for change in revision_set.changes
            if change.target_type == "gear"
        }
    )
    changed_axis_ids = sorted(
        {
            change.target_id
            for change in revision_set.changes
            if change.target_type == "axis"
        }
    )
    escapement_changed = any(
        change.target_type == "escapement" for change in revision_set.changes
    )

    meshes_by_gear: dict[str, list[str]] = {}
    for mesh_id, mesh in revised_project.meshes.items():
        meshes_by_gear.setdefault(mesh.driver_gear_id, []).append(mesh_id)
        meshes_by_gear.setdefault(mesh.driven_gear_id, []).append(mesh_id)
    changed_mesh_ids = sorted(
        {
            mesh_id
            for gear_id in changed_gear_ids
            for mesh_id in meshes_by_gear.get(gear_id, [])
        }
    )

    escape_path = set(
        revised_train.axes[revised_project.escapement.axis_id].path_meshes
    )
    children = _children_map(revised_project)
    affected_axes: set[str] = set()
    dependency_paths: list[dict[str, Any]] = []
    for mesh_id in changed_mesh_ids:
        mesh = revised_project.meshes[mesh_id]
        driven_axis_id = revised_train.meshes[mesh_id].driven_axis_id
        subtree = _subtree(driven_axis_id, children)
        path_via_escape = mesh_id in escape_path
        if path_via_escape:
            affected_axes.update(revised_project.axes)
            closure_reason = "mesh_on_root_to_escapement_path_changes_anchor_speed"
        else:
            affected_axes.update(subtree)
            closure_reason = "driven_axis_and_downstream_subtree"
        dependency_paths.append(
            {
                "changed_gear_ids": [
                    gear_id
                    for gear_id in changed_gear_ids
                    if gear_id
                    in {mesh.driver_gear_id, mesh.driven_gear_id}
                ],
                "mesh_id": mesh_id,
                "branch_id": mesh.branch_id,
                "driven_axis_id": driven_axis_id,
                "affected_axes": (
                    sorted(revised_project.axes)
                    if path_via_escape
                    else sorted(subtree)
                ),
                "closure_reason": closure_reason,
            }
        )
    if escapement_changed:
        affected_axes.update(revised_project.axes)
        dependency_paths.append(
            {
                "changed_gear_ids": [],
                "mesh_id": None,
                "branch_id": "*",
                "driven_axis_id": revised_project.escapement.axis_id,
                "affected_axes": sorted(revised_project.axes),
                "closure_reason": "escapement_parameter_changes_period_and_all_speeds",
            }
        )
    for axis_id in changed_axis_ids:
        if axis_id in revised_project.axes:
            affected_axes.add(axis_id)
            dependency_paths.append(
                {
                    "changed_gear_ids": [],
                    "mesh_id": None,
                    "branch_id": revised_train.axes[axis_id].branch_id,
                    "driven_axis_id": axis_id,
                    "affected_axes": [axis_id],
                    "closure_reason": "axis_parameter_change",
                }
            )

    affected_branches = _branches_for_axes(
        revised_project, affected_axes
    )
    changed_meshes_output = []
    for mesh_id in changed_mesh_ids:
        before = baseline_train.meshes[mesh_id]
        after = revised_train.meshes[mesh_id]
        changed_meshes_output.append(
            {
                "mesh_id": mesh_id,
                "branch_id": after.branch_id,
                "driver_axis_id": after.driver_axis_id,
                "driven_axis_id": after.driven_axis_id,
                "ratio_before": _clean(before.actual_ratio),
                "ratio_after": _clean(after.actual_ratio),
                "ratio_delta": _clean(after.actual_ratio - before.actual_ratio),
                "ratio_changed": not math.isclose(
                    before.actual_ratio,
                    after.actual_ratio,
                    rel_tol=1e-10,
                    abs_tol=1e-12,
                ),
            }
        )

    for segment in baseline_run["segments"]:
        for operation in segment.get("operations", []):
            if operation.get("type") != "set_hands":
                continue
            target_axis = operation.get("target_axis_id")
            if target_axis in affected_axes:
                continue
            if target_axis is None:
                continue
            target_before = baseline_train.axes[target_axis].cumulative_ratio
            target_after = revised_train.axes[target_axis].cumulative_ratio
            if not math.isclose(
                target_before,
                target_after,
                rel_tol=1e-10,
                abs_tol=1e-12,
            ):
                affected_axes.update(revised_project.axes)

    affected_segments = _affected_segment_ids(
        baseline_run,
        affected_axes,
        escapement_changed,
        static_trigger=any(
            change.target_type == "axis"
            and change.field == "initial_angle"
            for change in revision_set.changes
        ),
    )
    affected_segment_set = set(affected_segments)
    all_segment_ids = [item["segment_id"] for item in baseline_run["segments"]]
    unaffected_segments = [
        segment_id
        for segment_id in all_segment_ids
        if segment_id not in affected_segment_set
    ]

    local_run = _merge_local_recompute(
        baseline_run,
        revised_full_run,
        affected_axes=affected_axes,
        affected_segment_ids=affected_segment_set,
        escapement_changed=escapement_changed,
        timekeeping_axis_id=revised_project.design_reference.timekeeping_axis_id,
    )

    return {
        "revision_ids": [change.id for change in revision_set.changes],
        "changed": {
            "gear_ids": changed_gear_ids,
            "axis_ids": changed_axis_ids,
            "mesh_ids": changed_mesh_ids,
            "meshes": changed_meshes_output,
            "escapement_changed": escapement_changed,
        },
        "affected": {
            "axes": sorted(affected_axes),
            "branches": sorted(affected_branches),
            "segments": affected_segments,
            "dependency_paths": dependency_paths,
        },
        "unaffected": {
            "axes": sorted(set(revised_project.axes) - affected_axes),
            "branches": sorted(
                set(
                    mesh.branch_id
                    for mesh in revised_project.meshes.values()
                )
                - affected_branches
            ),
            "segments": unaffected_segments,
        },
        "local_recompute": {
            "strategy": (
                "dependency closure; affected axes and affected segment "
                "suffix replaced, all other cells reuse baseline"
            ),
            "affected_segment_count": len(affected_segments),
            "unaffected_segment_count": len(unaffected_segments),
            "reused_axis_cells": (
                len(affected_segments)
                * max(0, len(revised_project.axes) - len(affected_axes))
                + len(unaffected_segments) * len(revised_project.axes)
            ),
            "result": local_run,
        },
    }


def _affected_segment_ids(
    baseline_run: dict[str, Any],
    affected_axes: set[str],
    escapement_changed: bool,
    *,
    static_trigger: bool,
) -> list[str]:
    if not affected_axes and not escapement_changed:
        return []
    trigger_sequence: int | None = None
    for segment in baseline_run["segments"]:
        sequence = int(segment["sequence"])
        running = bool(segment["state"]["running"])
        has_hand_op = any(
            operation.get("type") == "set_hands"
            for operation in segment.get("operations", [])
        )
        affected_motion = any(
            abs(segment["axes"].get(axis_id, {}).get("speed_rpm", 0.0)) > 1.0e-12
            for axis_id in affected_axes
        )
        trigger = (
            (running and (affected_motion or escapement_changed))
            or has_hand_op
            or (static_trigger and sequence == baseline_run["segments"][0]["sequence"])
        )
        if trigger:
            trigger_sequence = sequence
            break
    if trigger_sequence is None:
        return []
    return [
        segment["segment_id"]
        for segment in baseline_run["segments"]
        if int(segment["sequence"]) >= trigger_sequence
    ]


def _merge_local_recompute(
    baseline_run: dict[str, Any],
    revised_full_run: dict[str, Any],
    *,
    affected_axes: set[str],
    affected_segment_ids: set[str],
    escapement_changed: bool,
    timekeeping_axis_id: str,
) -> dict[str, Any]:
    local = copy.deepcopy(baseline_run)
    local["mode"] = "local_recompute_merged"
    local["train_analysis"] = copy.deepcopy(revised_full_run["train_analysis"])
    local["design_train_analysis"] = copy.deepcopy(
        revised_full_run["design_train_analysis"]
    )
    local["escapement_model"] = copy.deepcopy(
        revised_full_run["escapement_model"]
    )
    local["project_id"] = revised_full_run["project_id"]
    local["project_name"] = revised_full_run["project_name"]
    local["timeline"] = copy.deepcopy(revised_full_run["timeline"])

    full_by_id = {
        segment["segment_id"]: segment for segment in revised_full_run["segments"]
    }
    hands_by_axis: dict[str, set[str]] = {}
    for segment in revised_full_run["segments"]:
        for hand_id, hand in segment["hands"].items():
            hands_by_axis.setdefault(hand["axis_id"], set()).add(hand_id)

    local_segments: list[dict[str, Any]] = []
    for baseline_segment in baseline_run["segments"]:
        segment_id = baseline_segment["segment_id"]
        if segment_id not in affected_segment_ids:
            reused = copy.deepcopy(baseline_segment)
            reused["result_origin"] = "reused_baseline"
            reused["recomputed_axes"] = []
            reused["reused_axes"] = sorted(baseline_run["train_analysis"]["axes"])
            local_segments.append(reused)
            continue
        full_segment = full_by_id[segment_id]
        merged = copy.deepcopy(baseline_segment)
        merged["result_origin"] = "local_recomputed"
        merged["recomputed_axes"] = sorted(affected_axes)
        merged["reused_axes"] = sorted(
            set(baseline_run["train_analysis"]["axes"]) - affected_axes
        )
        merged["operations"] = copy.deepcopy(full_segment["operations"])
        if escapement_changed:
            merged["state"] = copy.deepcopy(full_segment["state"])
            merged["release_count"] = full_segment["release_count"]
            merged["release_records"] = copy.deepcopy(
                full_segment["release_records"]
            )
        for axis_id in affected_axes:
            if axis_id in full_segment["axes"]:
                merged["axes"][axis_id] = copy.deepcopy(
                    full_segment["axes"][axis_id]
                )
                for hand_id in hands_by_axis.get(axis_id, set()):
                    if hand_id in full_segment["hands"]:
                        merged["hands"][hand_id] = copy.deepcopy(
                            full_segment["hands"][hand_id]
                        )
        if timekeeping_axis_id in affected_axes:
            merged["deviation"] = copy.deepcopy(full_segment["deviation"])
        local_segments.append(merged)

    local["segments"] = local_segments
    local["operation_log"] = [
        operation
        for segment in local_segments
        for operation in segment.get("operations", [])
    ]
    local["release_records"] = [
        release
        for segment in local_segments
        for release in segment.get("release_records", [])
    ]
    local["local_recompute"] = {
        "affected_axes": sorted(affected_axes),
        "affected_segments": sorted(
            affected_segment_ids,
            key=lambda segment_id: next(
                item["sequence"]
                for item in baseline_run["segments"]
                if item["segment_id"] == segment_id
            ),
        ),
    }
    return local


def _children_map(project: Project) -> dict[str, list[str]]:
    children: dict[str, list[str]] = {axis_id: [] for axis_id in project.axes}
    for mesh in project.meshes.values():
        driver = project.gears[mesh.driver_gear_id].axis_id
        driven = project.gears[mesh.driven_gear_id].axis_id
        children[driver].append(driven)
    return children


def _subtree(root_axis_id: str, children: dict[str, list[str]]) -> set[str]:
    result: set[str] = set()
    stack = [root_axis_id]
    while stack:
        axis_id = stack.pop()
        if axis_id in result:
            continue
        result.add(axis_id)
        stack.extend(children.get(axis_id, []))
    return result


def _branches_for_axes(
    project: Project,
    axis_ids: set[str],
) -> set[str]:
    branches: set[str] = set()
    for mesh in project.meshes.values():
        driver_axis = project.gears[mesh.driver_gear_id].axis_id
        driven_axis = project.gears[mesh.driven_gear_id].axis_id
        if driver_axis in axis_ids or driven_axis in axis_ids:
            branches.add(mesh.branch_id)
    return branches


def _clean(value: float) -> float:
    if abs(value) < 5e-14:
        value = 0.0
    return float(f"{value:.12g}")
