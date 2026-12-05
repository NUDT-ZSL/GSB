from __future__ import annotations

from pathlib import Path
from typing import Any

from .io_utils import write_json
from .incremental import run_revision_workflow


def build_acceptance_report(
    dataset: dict[str, Any],
    analysis: dict[str, Any],
    incremental_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """以生成时内嵌真值为基准，逐项核对五类结果。"""
    cfg = dataset["cfg"]
    gt = dataset.get("ground_truth") or {}
    tol_offset = int(cfg["timeline"]["offset_tolerance_ms"])
    tol_mapping = int(cfg["timeline"]["action_mapping_tolerance_ms"])
    checks: list[dict[str, Any]] = []

    def add(check_id: str, name: str, passed: bool, detail: Any) -> None:
        checks.append({"check_id": check_id, "name": name, "passed": bool(passed), "detail": detail})

    # 1) 偏移估计 vs 起录偏移真值（2ms 内，参考机位为 0）
    offset_rows = {row["camera_id"]: row for row in analysis["offset_table"]["cameras"]}
    truth_offsets = gt.get("start_offsets_ms", {})
    for cam_id, truth in truth_offsets.items():
        row = offset_rows.get(cam_id)
        est = int(row["estimated_offset_ms"]) if row else None
        err = abs(est - int(truth)) if est is not None else None
        ref_ok = True
        if cam_id == cfg["reference_camera"]:
            ref_ok = est == 0 and int(truth) == 0
        add(
            f"offset-vs-truth-{cam_id}",
            f"偏移估计 {cam_id} 对真值 {truth}ms 误差 ≤ {tol_offset}ms 且参考机位为零",
            err is not None and err <= tol_offset and ref_ok and row["audio_beat_agree_within_2ms"],
            {
                "estimated_offset_ms": est,
                "truth_offset_ms": int(truth),
                "error_ms": err,
                "direction_estimate": row["direction"] if row else None,
                "direction_truth": gt.get("directions", {}).get(cam_id),
                "audio_xc_offset_ms": row["audio_xc_offset_ms"] if row else None,
                "beat_marker_xc_offset_ms": row["beat_marker_offset_ms"] if row else None,
                "beat_train_fft_top_peak_ms": row["beat_train_xc_offset_ms"] if row else None,
                "beat_paired_count": row["beat_pairs"]["paired_beat_count"] if row else None,
            },
        )

    # 2) 统一时间基映射与动作对照
    alignment = analysis["action_alignment"]
    add(
        "mapping-action-cross-camera",
        f"同一动作标记跨机位时刻差 ≤ {tol_mapping}ms",
        bool(alignment["all_actions_within_tolerance"])
        and int(alignment["max_cross_camera_spread_ms"]) <= tol_mapping,
        {
            "max_cross_camera_spread_ms": alignment["max_cross_camera_spread_ms"],
            "actions_checked": len(alignment["actions"]),
            "failed_actions": [
                a["action_id"] for a in alignment["actions"] if not a["within_mapping_tolerance"]
            ],
        },
    )
    integer_records_ok = True
    sample = []
    for cam_id, table in analysis["mapping_table"]["cameras"].items():
        for group in ("frame_schedule", "beat_schedule", "action_mapping"):
            for row in table[group]:
                before = row.get("local_ms_before")
                after = row.get("unified_ms_after")
                if before is not None and not isinstance(before, int):
                    integer_records_ok = False
                if after is not None and not isinstance(after, int):
                    integer_records_ok = False
        sample.append(
            {
                "camera_id": cam_id,
                "offset_used_ms": table["offset_used_ms"],
                "frame_rows": table["frame_row_count"],
                "beat_rows": table["beat_row_count"],
                "action_rows": table["action_row_count"],
                "sample_frame": table["frame_schedule"][0],
                "sample_action": next(
                    (r for r in table["action_mapping"] if r["ref_id"] == "ACT-04"), None
                ),
            }
        )
    add("mapping-before-after-integer", "映射前后逐项记录均为整数毫秒", integer_records_ok, {"camera_samples": sample})

    # 3) 切换清单 vs 独立贪心 / 穷举最优 / 约束
    plan = analysis["switch_plan"]
    cross = plan["independent_greedy"]["comparison"]
    add(
        "switch-vs-independent-greedy",
        "DP 切换清单与独立按节点贪心可复算结果一致（或目标值/违反项等价）",
        cross["verdict"] in ("exact_match", "objective_and_violation_equivalent")
        and plan["constraints"]["constraints_satisfied"],
        {
            "verdict": cross["verdict"],
            "switch_list_equal": cross["switch_list_equal"],
            "segment_choices_equal": cross["segment_choices_equal"],
            "objective_values": cross["objective_values"],
            "dp_constraint_violations": cross["dp_constraint_violations"],
            "greedy_suppression_events": cross["greedy_suppression_events"],
            "canonical_switch_list": plan["switch_list"],
        },
    )
    brute = plan.get("brute_force_check", {})
    add(
        "switch-dp-equals-brute-optimum",
        "DP 目标值与 3 机位全段穷举最优一致",
        bool(brute.get("objective_match")),
        {"dp": brute.get("dp_objective_value"), "brute": brute.get("brute_force_objective_value")},
    )
    switch_fields_ok = all(
        all(isinstance(sw[k], int) for k in ("switch_time_ms",))
        and sw["prev_camera_id"] != sw["next_camera_id"]
        and sw["node_id"]
        for sw in plan["switch_list"]
    )
    add("switch-records-well-formed", "每条切换含时刻/前机位/后机位/节点标识且时刻为整数", switch_fields_ok,
        {"switch_count": len(plan["switch_list"])})

    # 4) 遮挡冲突 vs 注入真值：全部命中且无多余误报
    injected = gt.get("injected_occlusions", [])
    conflicts = analysis["conflict_list"]["conflicts"]
    keyed = {(cf["node_id"], cf["blocked_camera_id"], cf["blocked_queue_id"]): cf for cf in conflicts}
    for inj in injected:
        cf = keyed.get((inj["node_id"], inj["camera_id"], inj["queue_id"]))
        passed = (
            cf is not None
            and cf["start_ms"] == int(inj["window_start_ms"])
            and cf["end_ms"] == int(inj["window_end_ms"])
            and bool(cf.get("suggested_camera_id"))
            and set(inj["blocker_actor_ids"]).issubset(set(cf["blocker_actor_ids"]))
        )
        add(
            f"occlusion-hit-{inj['id']}",
            f"注入遮挡样本 {inj['id']}（{inj['node_id']}/{inj['camera_id']}/{inj['queue_id']}）被冲突清单命中",
            passed,
            {
                "injected": inj,
                "detected": None if cf is None else {
                    "conflict_id": cf["conflict_id"],
                    "start_ms": cf["start_ms"],
                    "end_ms": cf["end_ms"],
                    "suggested_camera_id": cf["suggested_camera_id"],
                    "blocker_actor_ids": cf["blocker_actor_ids"],
                },
            },
        )
    conflict_keys = set(keyed)
    injected_keys = {(i["node_id"], i["camera_id"], i["queue_id"]) for i in injected}
    add(
        "occlusion-no-false-positive",
        "冲突清单键集合与注入样本完全一致（未注入切换点不误报）",
        conflict_keys == injected_keys,
        {"detected_keys": sorted(map(list, conflict_keys)), "injected_keys": sorted(map(list, injected_keys))},
    )
    audit_keys = {
        (pair["node_id"], pair["camera_id"], pair["queue_id"])
        for pair in analysis["sight_audit"]["blocked_pairs"]
    }
    add(
        "occlusion-geometric-audit-exact",
        "全节点×全机位几何扫描的遮挡集合与注入集合逐项相同",
        audit_keys == injected_keys,
        {"audit_blocked_keys": sorted(map(list, audit_keys))},
    )
    for cf in conflicts:
        add(
            f"conflict-localization-{cf['conflict_id']}",
            f"冲突 {cf['conflict_id']} 可定位到队形坐标与机位视线并给出替代机位",
            bool(cf.get("camera_xy")) and bool(cf.get("target_centroid_xy")) and bool(cf.get("alternative_ranking")),
            {"conflict_id": cf["conflict_id"], "diagnosis": cf["diagnosis"]},
        )

    # 5) 局部重算一致性与闭包非退化
    if incremental_report is not None:
        comp = incremental_report["local_vs_full_comparison"]
        add(
            "incremental-local-vs-full",
            "修订后闭包局部重算与全量重算逐片段一致",
            bool(comp["all_fragments_match"]) and comp["first_divergent_fragment_id"] is None,
            {
                "conclusion": incremental_report["consistency_conclusion"],
                "item_count": comp["item_count"],
                "matched_count": comp["matched_count"],
                "first_divergent_fragment_id": comp["first_divergent_fragment_id"],
            },
        )
        add(
            "incremental-closure-not-full-show",
            "受影响片段闭包为真子集，未退化为整场重算",
            bool(incremental_report["non_degenerate_closure"])
            and not incremental_report["closure"]["closure_is_full_show"],
            {
                "closure_counts": incremental_report["closure"]["counts"],
                "total_counts": incremental_report["closure"]["total_counts"],
                "segment_ids": incremental_report["closure"]["segment_ids"],
                "switch_ids": incremental_report["closure"]["switch_ids"],
                "conflict_ids": incremental_report["closure"]["conflict_ids"],
                "recomputed_units": incremental_report["recompute_execution"]["local_recomputed_units"],
                "reused_units_count": incremental_report["recompute_execution"]["local_reused_units_count"],
            },
        )

    passed_count = sum(1 for check in checks if check["passed"])
    report = {
        "schema": "dance-workbench/acceptance-report/v1",
        "all_passed": passed_count == len(checks),
        "check_count": len(checks),
        "passed_count": passed_count,
        "failed_check_ids": [check["check_id"] for check in checks if not check["passed"]],
        "checks": checks,
    }
    return report


def run_acceptance_pipeline(data_dir: str, out_dir: str) -> dict[str, Any]:
    from .dataset import load_dataset
    from .pipeline import run_full_pipeline

    bundle = run_full_pipeline(data_dir, out_dir)
    dataset = bundle["dataset"]
    analysis = bundle["analysis"]
    demo = dataset["cfg"].get("revision_demo")
    incremental_report = None
    if demo:
        incremental_report = run_revision_workflow(
            dataset,
            analysis,
            demo["camera_id"],
            int(demo["revised_start_offset_ms"]),
            reason=demo.get("reason"),
            out_path=Path(out_dir) / "incremental_report.json",
        )
    acceptance = build_acceptance_report(dataset, analysis, incremental_report)
    write_json(Path(out_dir) / "acceptance_report.json", acceptance)
    return acceptance
