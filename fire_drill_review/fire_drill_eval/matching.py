from __future__ import annotations

import math
from typing import Any

from .geometry import expected_bearing_deg
from .util import angular_error_deg, clamp


def evaluate_work_point(step: dict[str, Any], event: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    point = step["work_point"]
    origin = plan.get("array_origin_m", [0.0, 0.0])
    expected_bearing = expected_bearing_deg(float(point["x_m"]), float(point["y_m"]), origin)
    localization = event.get("localization", {})
    estimated = float(localization.get("solver_azimuth_deg", event.get("solver_azimuth_deg", 0.0)))
    error = angular_error_deg(estimated, expected_bearing)
    distance_m = float(
        ((float(point["x_m"]) - float(origin[0])) ** 2 + (float(point["y_m"]) - float(origin[1])) ** 2) ** 0.5
    )
    radius = float(point.get("radius_m", 2.0))
    if distance_m > 0 and radius < distance_m:
        angular_footprint = float(math.degrees(math.asin(clamp(radius / distance_m, 0.0, 1.0))))
    else:
        angular_footprint = 90.0
    configured_tolerance = float(point.get("azimuth_tolerance_deg", 15.0))
    hit = bool(error <= configured_tolerance)
    coordinate_range_hit = bool(error <= configured_tolerance + angular_footprint)
    return {
        "point_id": point["point_id"],
        "point_name": point["name"],
        "work_point_x_m": point["x_m"],
        "work_point_y_m": point["y_m"],
        "work_point_radius_m": radius,
        "work_point_distance_m": round(distance_m, 3),
        "expected_azimuth_deg": round(expected_bearing, 3),
        "estimated_azimuth_deg": estimated,
        "azimuth_error_to_point_deg": round(error, 3),
        "azimuth_tolerance_deg": configured_tolerance,
        "coordinate_angular_footprint_deg": round(angular_footprint, 3),
        "azimuth_hit": hit,
        "coordinate_range_hit": coordinate_range_hit,
        "localization_confidence": localization.get("azimuth_confidence"),
        "low_confidence": localization.get("low_confidence", False),
    }


def match_steps(events: list[dict[str, Any]], plan: dict[str, Any]) -> dict[str, Any]:
    assigned_event_ids: set[str] = set()
    step_results: list[dict[str, Any]] = []
    mappings: list[dict[str, Any]] = []
    candidate_rows: list[dict[str, Any]] = []

    for step in plan["steps"]:
        window_start = float(step["window_start_s"])
        window_end = float(step["window_end_s"])
        target = float(step["target_time_s"])
        required_type = step["required_type"]
        type_candidates = [event for event in events if event["event_type"] == required_type]
        window_candidates = [
            event for event in type_candidates
            if window_start <= float(event["start_s"]) <= window_end
        ]

        for event in type_candidates:
            offset = float(event["start_s"]) - target
            candidate_rows.append({
                "step_id": step["step_id"],
                "step_order": step["order"],
                "required_type": required_type,
                "event_id": event["event_id"],
                "event_type": event["event_type"],
                "event_start_s": event["start_s"],
                "event_end_s": event["end_s"],
                "target_time_s": target,
                "tolerance_s": step["tolerance_s"],
                "window_start_s": window_start,
                "window_end_s": window_end,
                "time_offset_s": round(offset, 6),
                "in_window": window_start <= float(event["start_s"]) <= window_end,
                "assigned_before": event["event_id"] in assigned_event_ids,
                "selected": False,
                "match_score": round(abs(offset) + (1.0 - float(event.get("detection_confidence", 0.5))), 6),
                "reason": "",
            })

        available = [event for event in window_candidates if event["event_id"] not in assigned_event_ids]
        available.sort(
            key=lambda event: (
                abs(float(event["start_s"]) - target),
                -float(event.get("detection_confidence", 0.5)),
                float(event["start_s"]),
                event["event_id"],
            )
        )

        base_result = {
            "step_id": step["step_id"],
            "order": step["order"],
            "step_name": step["name"],
            "required_type": required_type,
            "target_time_s": target,
            "tolerance_s": float(step["tolerance_s"]),
            "window_start_s": window_start,
            "window_end_s": window_end,
            "work_point": step["work_point"],
            "matched_event_id": None,
            "completion_status": "omitted",
            "sequence_status": "not_evaluated",
            "summary_status": "遗漏",
            "reason_code": None,
            "reason": "",
            "time_offset_s": None,
            "azimuth_check": None,
        }

        if available:
            chosen = available[0]
            assigned_event_ids.add(chosen["event_id"])
            azimuth_check = evaluate_work_point(step, chosen, plan)
            offset = float(chosen["start_s"]) - target
            reason = (
                f"类型 {required_type} 相符；事件 {chosen['event_id']} 起点 "
                f"{chosen['start_s']:.2f}s 位于容差窗 [{window_start:.2f}, {window_end:.2f}]s，"
                f"相对目标时刻偏移 {offset:+.2f}s；按时刻贴近度与检测置信度确定性选中。"
            )
            base_result.update({
                "matched_event_id": chosen["event_id"],
                "completion_status": "completed",
                "summary_status": "已完成",
                "reason_code": "matched",
                "reason": reason,
                "time_offset_s": round(offset, 6),
                "azimuth_check": azimuth_check,
            })
            mapping = {
                "mapping_id": f"MAP-{step['step_id']}",
                "step_id": step["step_id"],
                "step_order": step["order"],
                "step_name": step["name"],
                "required_type": required_type,
                "event_id": chosen["event_id"],
                "event_type": chosen["event_type"],
                "event_start_s": chosen["start_s"],
                "event_end_s": chosen["end_s"],
                "target_time_s": target,
                "tolerance_s": step["tolerance_s"],
                "window_start_s": window_start,
                "window_end_s": window_end,
                "time_offset_s": round(offset, 6),
                "match_basis": "event_start_s",
                "detection_confidence": chosen.get("detection_confidence"),
                "azimuth_check": azimuth_check,
                "reason": reason,
            }
            mappings.append(mapping)
            for row in candidate_rows:
                if row["step_id"] == step["step_id"] and row["event_id"] == chosen["event_id"]:
                    row["selected"] = True
                    row["reason"] = "选中并分配给本步骤"
                elif row["step_id"] == step["step_id"] and row["event_id"] in assigned_event_ids:
                    row["reason"] = "该事件已分配给更早/更高优先级步骤"
                elif row["step_id"] == step["step_id"]:
                    row["reason"] = "类型或容差窗不满足，或候选排序未选中"
        else:
            if not type_candidates:
                reason_code = "no_matching_type"
                reason = f"录音事件中没有任何类型为 {required_type} 的检测事件，判定为无同类事件。"
                nearest = None
            elif window_candidates and all(event["event_id"] in assigned_event_ids for event in window_candidates):
                reason_code = "occupied_by_higher_priority"
                occupied_ids = [event["event_id"] for event in window_candidates if event["event_id"] in assigned_event_ids]
                occupied_steps = [
                    mapping["step_id"] for mapping in mappings
                    if mapping["event_id"] in occupied_ids
                ]
                reason = (
                    f"存在 {required_type} 事件且在容差窗内，但候选事件 {occupied_ids} 已被顺序更早、"
                    f"优先级更高的步骤 {occupied_steps} 占用；同一事件不能重复归属。"
                )
                nearest = min(type_candidates, key=lambda event: abs(float(event["start_s"]) - target))
            else:
                reason_code = "out_of_time_tolerance"
                nearest = min(type_candidates, key=lambda event: abs(float(event["start_s"]) - target))
                delta = float(nearest["start_s"]) - target
                reason = (
                    f"检测到 {required_type} 事件 {nearest['event_id']}"
                    f"（{nearest['start_s']:.2f}-{nearest['end_s']:.2f}s），"
                    f"但起点相对目标 {target:.2f}s 偏移 {delta:+.2f}s，"
                    f"超出容差窗 [{window_start:.2f}, {window_end:.2f}]s。"
                )
            base_result.update({"reason_code": reason_code, "reason": reason})
            if nearest is not None:
                base_result["nearest_event_id"] = nearest["event_id"]
                base_result["nearest_event_start_s"] = nearest["start_s"]
                base_result["nearest_time_offset_s"] = round(float(nearest["start_s"]) - target, 6)
            for row in candidate_rows:
                if row["step_id"] == step["step_id"]:
                    if not row["in_window"]:
                        row["reason"] = "超出时限容差窗"
                    elif row["assigned_before"]:
                        row["reason"] = "已被更高优先级步骤占用"
                    else:
                        row["reason"] = "未成为可用候选"

        step_results.append(base_result)

    mapped_event_ids = {mapping["event_id"] for mapping in mappings}
    unmapped_events = [
        {
            "event_id": event["event_id"],
            "event_type": event["event_type"],
            "start_s": event["start_s"],
            "end_s": event["end_s"],
            "not_mapped_reason": "未被任何预案步骤按类型、容差和唯一性约束选中",
        }
        for event in events if event["event_id"] not in mapped_event_ids
    ]
    return {
        "step_results": step_results,
        "mappings": mappings,
        "candidate_rows": candidate_rows,
        "unmapped_events": unmapped_events,
        "assigned_event_ids": sorted(assigned_event_ids),
    }
