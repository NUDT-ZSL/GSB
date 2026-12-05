from __future__ import annotations

from pathlib import Path
from typing import Any

from .conflicts import audit_all_node_sights, detect_conflicts
from .delays import estimate_offsets, offsets_as_map
from .dataset import load_dataset
from .independent_greedy import compare_plans, greedy_node_select
from .io_utils import write_json
from .switching import (
    brute_force_optimum,
    build_cost_matrix,
    build_timeline_segments,
    solve_switch_plan,
)
from .timebase import build_action_alignment, build_mapping_table


def analyze_dataset(
    dataset: dict[str, Any],
    offset_overrides: dict[str, int] | None = None,
) -> dict[str, Any]:
    """运行完整分析链：偏移估计 -> 时基映射 -> 切换裁决 -> 遮挡检测。

    ``offset_overrides`` 用于起录时刻修订场景：被修订机位的有效偏移以
    修订值为准（偏移估计仍独立重算并保留在 offset_table 中）。
    """
    cfg = dataset["cfg"]
    timeline_cfg = cfg["timeline"]

    offset_table = estimate_offsets(dataset)
    estimated_map = offsets_as_map(offset_table)
    effective_offsets = dict(estimated_map)
    offset_sources = {cam_id: "audio_beat_xcorr_estimate" for cam_id in estimated_map}
    if offset_overrides:
        for cam_id, value in offset_overrides.items():
            effective_offsets[cam_id] = int(value)
            offset_sources[cam_id] = "start_time_revision_override"

    mapping_table = build_mapping_table(dataset, effective_offsets, offset_sources)
    action_alignment = build_action_alignment(
        dataset,
        mapping_table,
        int(timeline_cfg["action_mapping_tolerance_ms"]),
        int(timeline_cfg["frame_tolerance_ms"]),
    )

    segments, candidate_nodes = build_timeline_segments(cfg)
    camera_durations = {
        cam_id: int(cam_data["frames"]["duration_ms"])
        for cam_id, cam_data in dataset["cameras"].items()
    }
    cost_matrix, fit_matrix, coverage_matrix = build_cost_matrix(
        cfg, dataset["formations"], segments, effective_offsets, camera_durations
    )
    dp_plan = solve_switch_plan(cfg, segments, cost_matrix, fit_matrix, coverage_matrix)
    greedy_plan = greedy_node_select(cfg, segments, cost_matrix)
    cross_check = compare_plans(dp_plan, greedy_plan)
    brute_check = brute_force_optimum(cfg, segments, cost_matrix)
    dp_objective = float(dp_plan["objective"]["objective_value"])
    brute_objective = brute_check.get("best_objective")
    brute_check_report = {
        "method": "exhaustive_enumeration_3_cameras_all_segments",
        "dp_objective_value": dp_objective,
        "brute_force_objective_value": brute_objective,
        "objective_match": brute_objective is not None and abs(dp_objective - float(brute_objective)) < 1e-4,
        "brute_force_choices": brute_check.get("best_choices"),
        "dp_choices": [seg["camera_id"] for seg in dp_plan["segments"]],
    }
    dp_plan["independent_greedy"] = {
        "switch_list": greedy_plan["switch_list"],
        "greedy_trace": greedy_plan["greedy_trace"],
        "objective": greedy_plan["objective"],
        "comparison": cross_check,
    }
    dp_plan["brute_force_check"] = brute_check_report

    conflict_list = detect_conflicts(
        cfg, dataset["formations"], dp_plan, effective_offsets, camera_durations
    )
    sight_audit = audit_all_node_sights(cfg, dataset["formations"])

    diagnosis = build_diagnosis(
        dataset,
        offset_table,
        mapping_table,
        action_alignment,
        dp_plan,
        conflict_list,
        sight_audit,
        effective_offsets,
        offset_sources,
    )

    return {
        "offset_table": offset_table,
        "mapping_table": mapping_table,
        "action_alignment": action_alignment,
        "switch_plan": dp_plan,
        "conflict_list": conflict_list,
        "sight_audit": sight_audit,
        "diagnosis": diagnosis,
        "effective_offsets": effective_offsets,
        "offset_sources": offset_sources,
        "segments": segments,
        "candidate_nodes": candidate_nodes,
        "cost_matrix": cost_matrix,
        "fit_matrix": fit_matrix,
        "coverage_matrix": coverage_matrix,
    }


def build_diagnosis(
    dataset: dict[str, Any],
    offset_table: dict[str, Any],
    mapping_table: dict[str, Any],
    action_alignment: dict[str, Any],
    switch_plan: dict[str, Any],
    conflict_list: dict[str, Any],
    sight_audit: dict[str, Any],
    effective_offsets: dict[str, int],
    offset_sources: dict[str, str],
) -> dict[str, Any]:
    """沿统一整数毫秒时间线合并偏移、节拍、动作、节点、切换、队形与冲突。"""
    cfg = dataset["cfg"]
    events: list[dict[str, Any]] = []

    for beat in dataset["score"]["beat_grid"]["beats_ms"]:
        events.append({"t_ms": int(beat), "event_type": "music_beat", "beat_ms": int(beat)})

    for action in dataset["score"]["action_markers"]["actions"]:
        per_camera = {}
        for cam_id in [cam["id"] for cam in cfg["cameras"]]:
            row = next(
                r for r in mapping_table["cameras"][cam_id]["action_mapping"] if r["ref_id"] == action["action_id"]
            )
            per_camera[cam_id] = row.get("unified_ms_after")
        events.append(
            {
                "t_ms": int(action["time_ms"]),
                "event_type": "dance_action",
                "action_id": action["action_id"],
                "name": action["name"],
                "node_id": action.get("node_id"),
                "canonical_unified_ms": int(action["time_ms"]),
                "mapped_unified_ms_per_camera": per_camera,
            }
        )

    for node in cfg["nodes"]:
        events.append(
            {
                "t_ms": int(node["time_ms"]),
                "event_type": "formation_node_candidate",
                "node_id": node["id"],
                "label": node["label"],
                "formation_id": node["formation"],
                "focus_queue": node["focus_queue"],
                "within_program": int(node["time_ms"]) <= int(cfg["timeline"]["program_duration_ms"]),
            }
        )

    for switch in switch_plan["switch_list"]:
        events.append(
            {
                "t_ms": int(switch["switch_time_ms"]),
                "event_type": "switch",
                "switch_id": switch["switch_id"],
                "node_id": switch["node_id"],
                "prev_camera_id": switch["prev_camera_id"],
                "next_camera_id": switch["next_camera_id"],
                "prev_camera_name": switch["prev_camera_name"],
                "next_camera_name": switch["next_camera_name"],
            }
        )

    for conflict in conflict_list["conflicts"]:
        events.append(
            {
                "t_ms": int(conflict["switch_time_ms"]),
                "event_type": "occlusion_conflict",
                "conflict_id": conflict["conflict_id"],
                "start_ms": conflict["start_ms"],
                "end_ms": conflict["end_ms"],
                "node_id": conflict["node_id"],
                "blocked_camera_id": conflict["blocked_camera_id"],
                "blocked_queue_id": conflict["blocked_queue_id"],
                "suggested_camera_id": conflict["suggested_camera_id"],
            }
        )

    events.sort(key=lambda event: (int(event["t_ms"]), event["event_type"]))

    formation_index = {kf["formation_id"]: kf for kf in dataset["formations"]["keyframes"]}
    formation_timeline = []
    for node in cfg["nodes"]:
        keyframe = formation_index[node["formation"]]
        formation_timeline.append(
            {
                "node_id": node["id"],
                "time_ms": int(node["time_ms"]),
                "formation_id": node["formation"],
                "focus_queue": node["focus_queue"],
                "coordinates": keyframe["placements"],
            }
        )

    conflict_localization = [
        {
            "conflict_id": conflict["conflict_id"],
            "node_id": conflict["node_id"],
            "switch_time_ms": conflict["switch_time_ms"],
            "conflict_window_ms": [conflict["start_ms"], conflict["end_ms"]],
            "formation_coordinates": formation_index[
                next(n["formation"] for n in cfg["nodes"] if n["id"] == conflict["node_id"])
            ]["placements"],
            "camera": {
                "camera_id": conflict["blocked_camera_id"],
                "xy": conflict["camera_xy"],
                "look_at_xy": next(
                    cam["look_at_xy"] for cam in cfg["cameras"] if cam["id"] == conflict["blocked_camera_id"]
                ),
            },
            "target_queue": {
                "queue_id": conflict["blocked_queue_id"],
                "centroid_xy": conflict["target_centroid_xy"],
                "actor_ids": conflict["target_actor_ids"],
            },
            "blockers": {
                "blocker_actor_ids": conflict["blocker_actor_ids"],
                "geometry_hits": conflict["geometry_hits"],
            },
            "suggested_alternative": {
                "camera_id": conflict["suggested_camera_id"],
                "camera_name": conflict["suggested_camera_name"],
                "ranking": conflict["alternative_ranking"],
            },
            "diagnosis": conflict["diagnosis"],
        }
        for conflict in conflict_list["conflicts"]
    ]

    return {
        "schema": "dance-workbench/diagnosis/v1",
        "dataset_id": cfg["dataset_id"],
        "seed": cfg["seed"],
        "time_base": "unified_integer_millisecond",
        "program_duration_ms": int(cfg["timeline"]["program_duration_ms"]),
        "min_switch_interval_ms": int(cfg["timeline"]["min_switch_interval_ms"]),
        "reference_camera": cfg["reference_camera"],
        "camera_sync": [
            {
                "camera_id": cam["id"],
                "camera_name": cam["name"],
                "position_xy": cam["position_xy"],
                "look_at_xy": cam["look_at_xy"],
                "effective_offset_ms": effective_offsets[cam["id"]],
                "offset_source": offset_sources.get(cam["id"]),
                "estimated_offset_ms": next(
                    row["estimated_offset_ms"] for row in offset_table["cameras"] if row["camera_id"] == cam["id"]
                ),
                "recording_window_unified_ms": [
                    effective_offsets[cam["id"]],
                    effective_offsets[cam["id"]] + int(dataset["cameras"][cam["id"]]["frames"]["duration_ms"]),
                ],
            }
            for cam in cfg["cameras"]
        ],
        "offset_table": offset_table,
        "action_alignment_summary": {
            "max_cross_camera_spread_ms": action_alignment["max_cross_camera_spread_ms"],
            "all_actions_within_tolerance": action_alignment["all_actions_within_tolerance"],
            "tolerance_ms": action_alignment["tolerance_ms"],
        },
        "switch_list": switch_plan["switch_list"],
        "switch_cross_check": switch_plan["independent_greedy"]["comparison"],
        "conflict_list": conflict_list["conflicts"],
        "sight_audit_blocked_pairs": sight_audit["blocked_pairs"],
        "formation_timeline": formation_timeline,
        "conflict_localization": conflict_localization,
        "timeline_events": events,
    }


def write_reports(analysis: dict[str, Any], out_dir: str | Path) -> dict[str, Path]:
    out = Path(out_dir)
    paths = {
        "offset_table": write_json(out / "offset_table.json", analysis["offset_table"]),
        "mapping_table": write_json(out / "mapping_table.json", analysis["mapping_table"]),
        "action_alignment": write_json(out / "action_alignment.json", analysis["action_alignment"]),
        "switch_list": write_json(out / "switch_list.json", analysis["switch_plan"]),
        "conflict_list": write_json(out / "conflict_list.json", analysis["conflict_list"]),
        "sight_audit": write_json(out / "sight_audit.json", analysis["sight_audit"]),
        "diagnosis": write_json(out / "diagnosis.json", analysis["diagnosis"]),
    }
    return paths


def run_full_pipeline(data_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    dataset = load_dataset(data_dir)
    analysis = analyze_dataset(dataset)
    paths = write_reports(analysis, out_dir)
    return {"dataset": dataset, "analysis": analysis, "paths": paths}
