from __future__ import annotations

from typing import Any


def greedy_node_select(
    cfg: dict[str, Any],
    segments: list[dict[str, Any]],
    cost_matrix: dict[str, dict[str, float | None]],
) -> dict[str, Any]:
    """独立实现的按节点贪心选段（与 DP 求解器分开编码、分开复核）。

    规则：按时间顺序遍历每个段左侧的舞谱换位节点；在该段可行机位中选
    段成本最低者（同分按配置中的机位顺序）；若首选机位与当前段机位不同，
    仅当与上一次实际切换的间隔不小于最小切换间隔时才切换，否则保留当前
    机位并记录一次约束抑制。
    """
    camera_order = [cam["id"] for cam in cfg["cameras"]]
    order_rank = {cam_id: index for index, cam_id in enumerate(camera_order)}
    min_interval = int(cfg["timeline"]["min_switch_interval_ms"])
    name_by_id = {cam["id"]: cam.get("name", cam["id"]) for cam in cfg["cameras"]}
    label_by_node = {node["id"]: node.get("label", node["id"]) for node in cfg.get("nodes", [])}

    def best_camera(segment_id: str) -> str:
        feasible = [
            cam_id
            for cam_id in camera_order
            if cost_matrix[segment_id][cam_id] is not None
        ]
        return min(
            feasible,
            key=lambda cam_id: (float(cost_matrix[segment_id][cam_id]), order_rank[cam_id]),
        )

    choices: list[str] = []
    trace: list[dict[str, Any]] = []
    last_switch_ms: int | None = None
    current_camera: str | None = None
    switch_penalty = float(cfg["timeline"]["switch_penalty"])

    for segment in segments:
        seg_id = segment["segment_id"]
        preferred = best_camera(seg_id)
        if current_camera is None:
            chosen = preferred
            action = "opening_best"
            trace.append({"node_id": None, "segment_id": seg_id, "action": action, "chosen_camera_id": chosen})
        elif preferred == current_camera:
            chosen = preferred
            action = "continue_same_camera"
            trace.append({"node_id": segment["left_node_id"], "segment_id": seg_id, "action": action, "chosen_camera_id": chosen})
        else:
            node_time = int(segment["start_ms"])
            node_id = segment["left_node_id"]
            gap_from_last = (
                None if last_switch_ms is None else node_time - int(last_switch_ms)
            )
            interval_ok = last_switch_ms is None or node_time - int(last_switch_ms) >= min_interval
            keep_cost = float(cost_matrix[seg_id][current_camera])
            best_cost = float(cost_matrix[seg_id][preferred])
            switch_total = best_cost + switch_penalty
            keep_total = keep_cost
            if not interval_ok:
                chosen = current_camera
                action = "suppressed_by_min_interval"
                trace.append(
                    {
                        "node_id": node_id,
                        "node_time_ms": node_time,
                        "preferred_camera_id": preferred,
                        "kept_camera_id": chosen,
                        "last_switch_time_ms": last_switch_ms,
                        "gap_ms": node_time - int(last_switch_ms),
                        "min_switch_interval_ms": min_interval,
                        "action": "suppress",
                    }
                )
            elif switch_total < keep_total:
                chosen = preferred
                previous_last = last_switch_ms
                last_switch_ms = node_time
                action = "switch"
                trace.append(
                    {
                        "node_id": node_id,
                        "switch_time_ms": node_time,
                        "from_camera_id": current_camera,
                        "to_camera_id": chosen,
                        "action": "switch",
                        "previous_last_switch_time_ms": previous_last,
                        "gap_from_last_switch_ms": gap_from_last,
                        "segment_cost_before": round(keep_cost, 6),
                        "segment_cost_after": round(best_cost, 6),
                        "switch_penalty": switch_penalty,
                        "switch_total": round(switch_total, 6),
                        "keep_total": round(keep_total, 6),
                    }
                )
            else:
                chosen = current_camera
                action = "keep_current_switch_not_cost_worth"
                trace.append(
                    {
                        "node_id": node_id,
                        "node_time_ms": node_time,
                        "preferred_camera_id": preferred,
                        "kept_camera_id": chosen,
                        "interval_ok": interval_ok,
                        "switch_total": round(switch_total, 6),
                        "keep_total": round(keep_total, 6),
                        "action": "keep",
                    }
                )
        choices.append(chosen)
        current_camera = chosen

    switches: list[dict[str, Any]] = []
    for index in range(1, len(segments)):
        if choices[index - 1] == choices[index]:
            continue
        segment = segments[index]
        node_id = segment["left_node_id"]
        switches.append(
            {
                "switch_id": f"SW-{node_id}",
                "node_id": node_id,
                "trigger_node_label": label_by_node.get(node_id),
                "switch_time_ms": int(segment["start_ms"]),
                "prev_camera_id": choices[index - 1],
                "next_camera_id": choices[index],
                "prev_camera_name": name_by_id[choices[index - 1]],
                "next_camera_name": name_by_id[choices[index]],
                "segment_before_id": segments[index - 1]["segment_id"],
                "segment_after_id": segment["segment_id"],
            }
        )

    segment_records = [
        {
            "segment_id": seg["segment_id"],
            "start_ms": seg["start_ms"],
            "end_ms": seg["end_ms"],
            "left_node_id": seg["left_node_id"],
            "focus_queue": seg.get("focus_queue"),
            "camera_id": cam_id,
            "camera_name": name_by_id[cam_id],
            "cost": cost_matrix[seg["segment_id"]][cam_id],
        }
        for seg, cam_id in zip(segments, choices)
    ]
    segment_cost = sum(float(cost_matrix[seg["segment_id"]][cam] or 1e6) for seg, cam in zip(segments, choices))
    switch_cost = float(cfg["timeline"]["switch_penalty"]) * len(switches)
    return {
        "schema": "dance-workbench/greedy-plan/v1",
        "solver": "independent_node_greedy",
        "segment_choices": segment_records,
        "switch_list": switches,
        "greedy_trace": trace,
        "objective": {
            "segment_cost_total": round(segment_cost, 6),
            "switch_cost_total": round(switch_cost, 6),
            "switch_count": len(switches),
            "objective_value": round(segment_cost + switch_cost, 6),
        },
    }


def compare_plans(dp_plan: dict[str, Any], greedy_plan: dict[str, Any]) -> dict[str, Any]:
    dp_keys = [(sw["node_id"], sw["switch_time_ms"], sw["prev_camera_id"], sw["next_camera_id"]) for sw in dp_plan["switch_list"]]
    gr_keys = [(sw["node_id"], sw["switch_time_ms"], sw["prev_camera_id"], sw["next_camera_id"]) for sw in greedy_plan["switch_list"]]
    lists_equal = dp_keys == gr_keys
    dp_choices = [seg["camera_id"] for seg in dp_plan["segments"]]
    gr_choices = [seg["camera_id"] for seg in greedy_plan["segment_choices"]]
    choices_equal = dp_choices == gr_choices
    dp_obj = dp_plan["objective"]["objective_value"]
    gr_obj = greedy_plan["objective"]["objective_value"]
    objective_equivalent = abs(dp_obj - gr_obj) < 1e-6
    dp_violations = dp_plan["constraints"]["violation_count"]
    return {
        "independent_greedy": "dance_workbench.independent_greedy.greedy_node_select",
        "switch_list_equal": bool(lists_equal),
        "segment_choices_equal": bool(choices_equal),
        "objective_values": {"dp": dp_obj, "greedy": gr_obj},
        "objective_equivalent": bool(objective_equivalent),
        "dp_constraint_violations": dp_violations,
        "greedy_suppression_events": [
            event for event in greedy_plan.get("greedy_trace", []) if event.get("action") == "suppress"
        ],
        "verdict": (
            "exact_match"
            if lists_equal and choices_equal
            else ("objective_and_violation_equivalent" if objective_equivalent and dp_violations == 0 else "mismatch")
        ),
        "dp_switch_keys": dp_keys,
        "greedy_switch_keys": gr_keys,
    }
