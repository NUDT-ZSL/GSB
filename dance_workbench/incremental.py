from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .conflicts import detect_conflicts
from .delays import estimate_one_camera
from .io_utils import stable_hash, write_json
from .pipeline import analyze_dataset
from .switching import build_cost_matrix, solve_switch_plan
from .timebase import build_camera_mapping


def compute_closure(base_analysis: dict[str, Any], camera_id: str) -> dict[str, Any]:
    """依据切换清单与映射依赖，计算某机位起录时刻修订后的受影响片段闭包。

    闭包规则（显式、可复核）：
    1. 切换清单中所选机位 == 被修订机位的段片段为种子；
    2. 切换记录中以前/后机位出现该机位的切换点，及其两侧段片段入闭包；
    3. 闭包切换点上挂载的遮挡冲突片段入闭包；
    4. 该机位的偏移估计单元与映射表单元为映射依赖根单元。
    """
    plan = base_analysis["switch_plan"]
    conflicts = base_analysis["conflict_list"]["conflicts"]
    segments = base_analysis["segments"]

    chosen_camera = {seg["segment_id"]: seg["camera_id"] for seg in plan["segments"]}
    switches = plan["switch_list"]
    conflicts_by_switch: dict[str, list[str]] = {}
    for conflict in conflicts:
        conflicts_by_switch.setdefault(conflict["switch_id"], []).append(conflict["conflict_id"])

    affected_segments: set[str] = set()
    affected_switches: set[str] = set()
    affected_conflicts: set[str] = set()
    reasons: list[dict[str, str]] = []

    for seg_id, cam_id in chosen_camera.items():
        if cam_id == camera_id:
            affected_segments.add(seg_id)
            reasons.append({"fragment": seg_id, "reason": f"切换清单中该段采用 {camera_id}"})

    for switch in switches:
        if camera_id in (switch["prev_camera_id"], switch["next_camera_id"]):
            affected_switches.add(switch["switch_id"])
            affected_segments.add(switch["segment_before_id"])
            affected_segments.add(switch["segment_after_id"])
            reasons.append(
                {
                    "fragment": switch["switch_id"],
                    "reason": f"切换点 {switch['node_id']} 涉及 {camera_id}（{switch['prev_camera_id']}->{switch['next_camera_id']}）",
                }
            )
            for conflict_id in conflicts_by_switch.get(switch["switch_id"], []):
                affected_conflicts.add(conflict_id)
                reasons.append({"fragment": conflict_id, "reason": f"挂载于受影响切换 {switch['switch_id']}"})

    segment_by_id = {seg["segment_id"]: seg for seg in segments}
    for seg_id in sorted(affected_segments):
        segment = segment_by_id[seg_id]
        node_id = segment.get("left_node_id")
        if node_id:
            switch_id = f"SW-{node_id}"
            if any(sw["switch_id"] == switch_id for sw in switches):
                affected_switches.add(switch_id)
                switch = next(sw for sw in switches if sw["switch_id"] == switch_id)
                affected_segments.add(switch["segment_before_id"])
                affected_segments.add(switch["segment_after_id"])
                for conflict_id in conflicts_by_switch.get(switch_id, []):
                    affected_conflicts.add(conflict_id)

    stage_units = [f"offset:{camera_id}", f"mapping:{camera_id}"]
    fragment_units = (
        [f"segment:{sid}" for sid in sorted(affected_segments)]
        + [f"switch:{sid}" for sid in sorted(affected_switches)]
        + [f"conflict:{cid}" for cid in sorted(affected_conflicts)]
    )
    total_counts = {
        "segments": len(segments),
        "switches": len(switches),
        "conflicts": len(conflicts),
        "camera_offset_units": len(base_analysis["offset_table"]["cameras"]),
        "camera_mapping_units": len(base_analysis["mapping_table"]["cameras"]),
    }
    closure_counts = {
        "segments": len(affected_segments),
        "switches": len(affected_switches),
        "conflicts": len(affected_conflicts),
        "stage_units": len(stage_units),
        "fragment_units": len(fragment_units),
        "total_fragment_units": total_counts["segments"] + total_counts["switches"] + total_counts["conflicts"],
    }
    return {
        "revised_camera_id": camera_id,
        "stage_units": stage_units,
        "segment_ids": sorted(affected_segments),
        "switch_ids": sorted(affected_switches),
        "conflict_ids": sorted(affected_conflicts),
        "fragment_unit_ids": fragment_units,
        "dependency_reasons": reasons,
        "counts": closure_counts,
        "total_counts": total_counts,
        "closure_segment_ratio": round(len(affected_segments) / max(1, len(segments)), 4),
        "closure_is_full_show": len(affected_segments) >= len(segments)
        and len(affected_switches) >= len(switches)
        and len(affected_conflicts) >= len(conflicts),
    }


def _recompute_closure_local(
    dataset: dict[str, Any],
    base: dict[str, Any],
    closure: dict[str, Any],
    camera_id: str,
    revised_offset_ms: int,
) -> dict[str, Any]:
    """只重算闭包内单元，其余单元复用基线结果，再确定性拼装方案。"""
    cfg = dataset["cfg"]
    data_dir = dataset["data_dir"]
    audio_manifest = dataset["audio_manifest"]
    sample_rate = int(audio_manifest["sample_rate_hz"])
    reference_id = cfg["reference_camera"]

    # 1) 偏移单元：只对被修订机位重新跑一次音频+节拍估计（PCM 不变，估计值不变；
    #    修订值作为该机位的有效同步偏移进入映射/覆盖）。
    ref_audio = None
    from .pcm import read_pcm_s16le

    ref_audio = read_pcm_s16le(data_dir / audio_manifest["tracks"][reference_id])
    ref_beats = dataset["cameras"][reference_id]["beats"]
    horizon_ms = max(int(cam["frames"]["duration_ms"]) for cam in dataset["cameras"].values())
    cam_cfg = next(cam for cam in cfg["cameras"] if cam["id"] == camera_id)
    recomputed_offset_row = estimate_one_camera(
        dataset, cam_cfg, ref_audio, ref_beats, horizon_ms, sample_rate
    )

    offset_table = {
        **base["offset_table"],
        "cameras": [
            recomputed_offset_row if row["camera_id"] == camera_id else row
            for row in base["offset_table"]["cameras"]
        ],
    }

    # 2) 映射单元：只重建被修订机位的映射表（使用修订后的有效偏移）。
    recomputed_camera_mapping = build_camera_mapping(
        dataset, camera_id, int(revised_offset_ms), "start_time_revision_override"
    )
    mapping_table = {
        **base["mapping_table"],
        "cameras": {
            **base["mapping_table"]["cameras"],
            camera_id: recomputed_camera_mapping,
        },
    }

    # 3) 片段成本单元：闭包段用修订后有效偏移重算成本矩阵中的对应段向量，
    #    非闭包段直接复用基线成本/适配/覆盖结果。
    effective_offsets = dict(base["effective_offsets"])
    effective_offsets[camera_id] = int(revised_offset_ms)
    camera_durations = {
        cam_id: int(cam_data["frames"]["duration_ms"])
        for cam_id, cam_data in dataset["cameras"].items()
    }
    fresh_cost, fresh_fit, fresh_coverage = build_cost_matrix(
        cfg, dataset["formations"], base["segments"], effective_offsets, camera_durations
    )
    closure_segment_set = set(closure["segment_ids"])
    merged_cost = {
        seg["segment_id"]: (
            fresh_cost[seg["segment_id"]]
            if seg["segment_id"] in closure_segment_set
            else base["cost_matrix"][seg["segment_id"]]
        )
        for seg in base["segments"]
    }
    merged_fit = {
        seg["segment_id"]: (
            fresh_fit[seg["segment_id"]]
            if seg["segment_id"] in closure_segment_set
            else base["fit_matrix"][seg["segment_id"]]
        )
        for seg in base["segments"]
    }
    merged_coverage = {
        seg["segment_id"]: (
            fresh_coverage[seg["segment_id"]]
            if seg["segment_id"] in closure_segment_set
            else base["coverage_matrix"][seg["segment_id"]]
        )
        for seg in base["segments"]
    }

    # 4) 切换单元：用拼装后的片段成本矩阵重新执行同一 DP 裁决（确定性装配），
    #    再重算闭包切换点上的冲突片段。
    local_plan = solve_switch_plan(cfg, base["segments"], merged_cost, merged_fit, merged_coverage)
    local_conflicts = detect_conflicts(
        cfg, dataset["formations"], local_plan, effective_offsets, camera_durations
    )

    recomputed_units = list(closure["stage_units"]) + closure["fragment_unit_ids"]
    reused_units = [
        f"offset:{row['camera_id']}"
        for row in base["offset_table"]["cameras"]
        if row["camera_id"] != camera_id
    ] + [
        f"mapping:{cam_id}"
        for cam_id in base["mapping_table"]["cameras"]
        if cam_id != camera_id
    ] + [
        f"segment:{seg['segment_id']}"
        for seg in base["segments"]
        if seg["segment_id"] not in closure_segment_set
    ] + [
        f"switch:{sw['switch_id']}"
        for sw in base["switch_plan"]["switch_list"]
        if sw["switch_id"] not in set(closure["switch_ids"])
    ] + [
        f"conflict:{cf['conflict_id']}"
        for cf in base["conflict_list"]["conflicts"]
        if cf["conflict_id"] not in set(closure["conflict_ids"])
    ]

    return {
        "offset_table": offset_table,
        "mapping_table": mapping_table,
        "switch_plan": local_plan,
        "conflict_list": local_conflicts,
        "effective_offsets": effective_offsets,
        "recomputed_units": recomputed_units,
        "reused_units": reused_units,
        "merged_cost_matrix": merged_cost,
    }


def _fragment_comparison(local: dict[str, Any], full: dict[str, Any], closure: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    first_divergent: str | None = None

    def record(unit_id: str, local_value: Any, full_value: Any, scope: str) -> bool:
        nonlocal first_divergent
        match = stable_hash(local_value) == stable_hash(full_value)
        checks.append(
            {
                "unit_id": unit_id,
                "scope": scope,
                "local_hash": stable_hash(local_value)[:16],
                "full_hash": stable_hash(full_value)[:16],
                "match": bool(match),
            }
        )
        if not match and first_divergent is None:
            first_divergent = unit_id
        return match

    local_plan = local["switch_plan"]
    full_plan = full["switch_plan"]
    local_seg = {seg["segment_id"]: seg for seg in local_plan["segments"]}
    full_seg = {seg["segment_id"]: seg for seg in full_plan["segments"]}
    for seg_id in sorted(full_seg):
        record(
            f"segment:{seg_id}",
            {
                "camera_id": local_seg[seg_id]["camera_id"],
                "fit_score": local_seg[seg_id]["fit_score"],
                "cost": local_seg[seg_id]["cost"],
                "covered": local_seg[seg_id]["covered"],
            },
            {
                "camera_id": full_seg[seg_id]["camera_id"],
                "fit_score": full_seg[seg_id]["fit_score"],
                "cost": full_seg[seg_id]["cost"],
                "covered": full_seg[seg_id]["covered"],
            },
            "segment",
        )

    local_sw = {sw["switch_id"]: sw for sw in local_plan["switch_list"]}
    full_sw = {sw["switch_id"]: sw for sw in full_plan["switch_list"]}
    for switch_id in sorted(set(local_sw) | set(full_sw)):
        record(
            f"switch:{switch_id}",
            local_sw.get(switch_id),
            full_sw.get(switch_id),
            "switch",
        )

    local_cf = {cf["conflict_id"]: cf for cf in local["conflict_list"]["conflicts"]}
    full_cf = {cf["conflict_id"]: cf for cf in full["conflict_list"]["conflicts"]}
    for conflict_id in sorted(set(local_cf) | set(full_cf)):
        record(
            f"conflict:{conflict_id}",
            local_cf.get(conflict_id),
            full_cf.get(conflict_id),
            "conflict",
        )

    cam_id = closure["revised_camera_id"]
    record(
        f"mapping:{cam_id}",
        local["mapping_table"]["cameras"][cam_id],
        full["mapping_table"]["cameras"][cam_id],
        "mapping",
    )
    record(
        f"offset:{cam_id}",
        local["offset_table"]["cameras"][next(i for i, r in enumerate(local["offset_table"]["cameras"]) if r["camera_id"] == cam_id)],
        full["offset_table"]["cameras"][next(i for i, r in enumerate(full["offset_table"]["cameras"]) if r["camera_id"] == cam_id)],
        "offset",
    )

    all_match = all(check["match"] for check in checks)
    closure_fragment_ids = set(
        closure["segment_ids"] + closure["switch_ids"] + closure["conflict_ids"]
    )

    def _belongs_to_closure(unit_id: str) -> bool:
        if unit_id in closure["stage_units"]:
            return True
        if unit_id.startswith(("segment:", "switch:", "conflict:")):
            return unit_id.split(":", 1)[1] in closure_fragment_ids
        return False

    closure_checks = [check for check in checks if _belongs_to_closure(check["unit_id"])]
    return {
        "item_count": len(checks),
        "matched_count": sum(1 for check in checks if check["match"]),
        "all_fragments_match": bool(all_match),
        "first_divergent_fragment_id": first_divergent,
        "checks": checks,
        "closure_scoped_check_count": len(closure_checks),
    }


def run_revision_workflow(
    dataset: dict[str, Any],
    base_analysis: dict[str, Any],
    camera_id: str,
    revised_offset_ms: int,
    reason: str | None = None,
    out_path: str | Path | None = None,
) -> dict[str, Any]:
    closure = compute_closure(base_analysis, camera_id)
    local = _recompute_closure_local(
        dataset, base_analysis, closure, camera_id, int(revised_offset_ms)
    )
    full = analyze_dataset(dataset, offset_overrides={camera_id: int(revised_offset_ms)})
    comparison = _fragment_comparison(local, full, closure)

    base_plan = base_analysis["switch_plan"]
    revised_plan = full["switch_plan"]
    base_choice_map = {seg["segment_id"]: seg["camera_id"] for seg in base_plan["segments"]}
    revised_choice_map = {seg["segment_id"]: seg["camera_id"] for seg in revised_plan["segments"]}
    changed_segments = [
        seg_id for seg_id in sorted(base_choice_map) if base_choice_map[seg_id] != revised_choice_map[seg_id]
    ]
    base_switch_keys = {(sw["node_id"], sw["prev_camera_id"], sw["next_camera_id"]) for sw in base_plan["switch_list"]}
    revised_switch_keys = {(sw["node_id"], sw["prev_camera_id"], sw["next_camera_id"]) for sw in revised_plan["switch_list"]}
    changed_switches = sorted(
        [f"SW-{node}" for node, _, _ in (revised_switch_keys ^ base_switch_keys)]
    )
    base_cf_keys = {cf["conflict_id"] for cf in base_analysis["conflict_list"]["conflicts"]}
    revised_cf_keys = {cf["conflict_id"] for cf in full["conflict_list"]["conflicts"]}

    base_cam_mapping = base_analysis["mapping_table"]["cameras"][camera_id]
    revised_cam_mapping = full["mapping_table"]["cameras"][camera_id]
    first_changed_mapping_row = None
    for group in ("frame_schedule", "beat_schedule", "action_mapping"):
        for before, after in zip(base_cam_mapping[group], revised_cam_mapping[group]):
            if stable_hash(before) != stable_hash(after):
                first_changed_mapping_row = f"mapping:{camera_id}:{group}:{before.get('ref_id')}"
                break
        if first_changed_mapping_row:
            break

    report = {
        "schema": "dance-workbench/incremental-report/v1",
        "revision": {
            "camera_id": camera_id,
            "camera_name": next(cam["name"] for cam in dataset["cfg"]["cameras"] if cam["id"] == camera_id),
            "previous_effective_offset_ms": int(base_analysis["effective_offsets"][camera_id]),
            "audio_estimated_offset_ms": int(
                next(
                    row["estimated_offset_ms"]
                    for row in base_analysis["offset_table"]["cameras"]
                    if row["camera_id"] == camera_id
                )
            ),
            "revised_start_offset_ms": int(revised_offset_ms),
            "delta_ms": int(revised_offset_ms) - int(base_analysis["effective_offsets"][camera_id]),
            "reason": reason,
        },
        "closure": closure,
        "recompute_execution": {
            "local_recomputed_units": local["recomputed_units"],
            "local_reused_units_count": len(local["reused_units"]),
            "local_recomputed_units_count": len(local["recomputed_units"]),
            "total_unit_count": len(local["recomputed_units"]) + len(local["reused_units"]),
            "note": "局部路径仅执行闭包单元；其余单元复用基线结果，全量路径使用修订输入重跑整条分析链。",
        },
        "local_vs_full_comparison": comparison,
        "revision_effect_on_plan": {
            "changed_segment_ids": changed_segments,
            "changed_switch_ids": changed_switches,
            "added_conflict_ids": sorted(revised_cf_keys - base_cf_keys),
            "removed_conflict_ids": sorted(base_cf_keys - revised_cf_keys),
            "first_changed_plan_fragment_id": (changed_segments + changed_switches)[0] if (changed_segments or changed_switches) else None,
            "first_changed_mapping_row": first_changed_mapping_row,
        },
        "consistency_conclusion": (
            "CONSISTENT: 闭包局部重算与全量重算逐片段逐项一致，首个分歧片段为空"
            if comparison["all_fragments_match"]
            else f"INCONSISTENT: 首个分歧片段 {comparison['first_divergent_fragment_id']}"
        ),
        "non_degenerate_closure": (
            not closure["closure_is_full_show"]
            and closure["counts"]["segments"] < closure["total_counts"]["segments"]
        ),
    }
    if out_path is not None:
        write_json(out_path, report)
    return report
