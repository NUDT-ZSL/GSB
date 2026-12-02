from __future__ import annotations

from typing import Any


def _break_for_route(
    route_id: str, breaks: list[dict[str, Any]]
) -> dict[str, Any] | None:
    return next(
        (event for event in breaks if event["route_id"] == route_id), None
    )


def _false_for_throat(
    throat_id: str, false_connections: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    return [
        event
        for event in false_connections
        if throat_id in event["throat_ids"]
    ]


def _missing_for_route(
    route_id: str, topology_diff: dict[str, Any]
) -> dict[str, Any] | None:
    return next(
        (
            item
            for item in topology_diff["missing_connections"]
            if item["route_id"] == route_id
        ),
        None,
    )


def _mismatches_for_throat(
    throat_id: str, topology_diff: dict[str, Any]
) -> list[dict[str, Any]]:
    return [
        item
        for item in topology_diff["endpoint_ownership_mismatches"]
        if item.get("assigned_throat") == throat_id
    ]


def build_connectivity_report(
    connections: dict[str, Any],
    route_results: list[dict[str, Any]],
    topology_diff: dict[str, Any],
    breaks: list[dict[str, Any]],
    false_connections: list[dict[str, Any]],
    skeleton_metrics: dict[str, Any],
    se_scale: int,
) -> dict[str, Any]:
    route_by_id = {route["route_id"]: route for route in route_results}
    route_reports: list[dict[str, Any]] = []

    for truth_route in connections["routes"]:
        route_id = truth_route["route_id"]
        throat_id = truth_route["throat_id"]
        result = route_by_id[route_id]
        break_event = _break_for_route(route_id, breaks)
        missing_item = _missing_for_route(route_id, topology_diff)
        false_events = _false_for_throat(throat_id, false_connections)
        ownership_mismatches = _mismatches_for_throat(throat_id, topology_diff)
        unusable_items: list[dict[str, Any]] = []

        if not result["existence_connected"]:
            unusable_items.append(
                {
                    "kind": "break",
                    "event_id": break_event["event_id"] if break_event else None,
                    "diff_item_id": missing_item["item_id"] if missing_item else None,
                    "cause_code": (
                        break_event["attribution"]["code"]
                        if break_event
                        else "NOISE_RESIDUE"
                    ),
                    "cause_label_zh": (
                        break_event["attribution"]["label_zh"]
                        if break_event
                        else "噪点残留"
                    ),
                    "location_xy": (
                        break_event["location_xy"] if break_event else None
                    ),
                    "reason_zh": (
                        "连接关系表声明该管路应连通，但骨架分裂为两个分量，"
                        "未形成跨缺口路径。"
                    ),
                }
            )
        for event in false_events:
            extra_item = next(
                (
                    item
                    for item in topology_diff["extra_connections"]
                    if item["event_id"] == event["event_id"]
                ),
                None,
            )
            unusable_items.append(
                {
                    "kind": "false_connection",
                    "event_id": event["event_id"],
                    "diff_item_id": extra_item["item_id"] if extra_item else None,
                    "cause_code": event["attribution"]["code"],
                    "cause_label_zh": event["attribution"]["label_zh"],
                    "location_xy": event["location_xy"],
                    "reason_zh": (
                        "该管路所在连通分量被伪连接污染，额外连通路径会改变"
                        "渗透率模拟的流量分配，不能作为有效输入。"
                    ),
                }
            )
        for mismatch in ownership_mismatches:
            unusable_items.append(
                {
                    "kind": "endpoint_ownership_mismatch",
                    "event_id": mismatch["item_id"],
                    "diff_item_id": mismatch["item_id"],
                    "cause_code": "ENDPOINT_OWNERSHIP_MISMATCH",
                    "cause_label_zh": "端点归属不符",
                    "location_xy": mismatch["position_xy"],
                    "reason_zh": (
                        "骨架端点未落在连接关系表声明的孔隙端，"
                        "无法把该段喉道归属到两端孔隙。"
                    ),
                }
            )

        if result["existence_connected"] and not false_events and not ownership_mismatches:
            verdict = "CONNECTED_VALID"
            verdict_zh = "连通且结构有效"
        elif result["existence_connected"] and false_events:
            verdict = "CONNECTED_WITH_FALSE_PATH"
            verdict_zh = "骨架连通但含伪连接"
        elif result["existence_connected"]:
            verdict = "CONNECTED_WITH_OWNERSHIP_ERROR"
            verdict_zh = "骨架连通但端点归属不符"
        else:
            verdict = "DISCONNECTED"
            verdict_zh = "断裂未连通"

        usable = bool(
            result["existence_connected"]
            and not false_events
            and not ownership_mismatches
            and not unusable_items
        )
        route_reports.append(
            {
                "route_id": route_id,
                "throat_id": throat_id,
                "pore_a": truth_route["pore_a"],
                "pore_b": truth_route["pore_b"],
                "truth_component_id": truth_route["truth_component"],
                "connected": bool(result["existence_connected"]),
                "connected_component_id": result["connected_component_id"],
                "associated_component_ids": result["associated_component_ids"],
                "skeleton_path_length_px": result["skeleton_path_length_px"],
                "skeleton_path_pixel_count": result["skeleton_path_pixel_count"],
                "connectivity_verdict": verdict,
                "connectivity_verdict_zh": verdict_zh,
                "usable_for_permeability_simulation": usable,
                "unusable_structural_items": unusable_items,
                "issue_count": len(unusable_items),
            }
        )

    connected_count = sum(1 for route in route_reports if route["connected"])
    usable_count = sum(
        1 for route in route_reports if route["usable_for_permeability_simulation"]
    )
    all_connected = connected_count == len(route_reports)
    all_usable = usable_count == len(route_reports)
    overall_usable = bool(all_connected and all_usable)
    overall_reasons = []
    if topology_diff["summary"]["missing_connection_count"]:
        overall_reasons.append(
            f"{topology_diff['summary']['missing_connection_count']} 条管路缺失连接"
        )
    if topology_diff["summary"]["extra_connection_count"]:
        overall_reasons.append(
            f"{topology_diff['summary']['extra_connection_count']} 条伪连接"
        )
    if topology_diff["summary"]["endpoint_ownership_mismatch_count"]:
        overall_reasons.append(
            f"{topology_diff['summary']['endpoint_ownership_mismatch_count']} 个端点归属不符"
        )

    if overall_usable:
        verdict = "VALID_FOR_PERMEABILITY_SIMULATION"
        verdict_zh = "可用于渗透率模拟"
        reason_zh = "全部管路骨架连通，拓扑差异表无缺失、伪连接或端点归属错误。"
    else:
        verdict = "NOT_VALID_FOR_PERMEABILITY_SIMULATION"
        verdict_zh = "不可用于渗透率模拟"
        reason_zh = "核验未通过：" + "；".join(overall_reasons) + "。"

    return {
        "schema_version": "1.0",
        "sample_id": connections["sample_id"],
        "se_scale": se_scale,
        "expected_route_count": connections["expected_route_count"],
        "route_count": len(route_reports),
        "routes": route_reports,
        "summary": {
            "connected_route_count": connected_count,
            "disconnected_route_count": len(route_reports) - connected_count,
            "usable_route_count": usable_count,
            "unusable_route_count": len(route_reports) - usable_count,
            "all_routes_connected": all_connected,
            "all_routes_usable": all_usable,
            "break_count": len(breaks),
            "false_connection_count": len(false_connections),
            "missing_connection_count": topology_diff["summary"][
                "missing_connection_count"
            ],
            "extra_connection_count": topology_diff["summary"][
                "extra_connection_count"
            ],
            "endpoint_ownership_mismatch_count": topology_diff["summary"][
                "endpoint_ownership_mismatch_count"
            ],
            "skeleton_pixel_count": skeleton_metrics["skeleton_pixel_count"],
            "skeleton_component_count": skeleton_metrics[
                "skeleton_component_count"
            ],
        },
        "overall_verdict": verdict,
        "overall_verdict_zh": verdict_zh,
        "usable_for_permeability_simulation": overall_usable,
        "reason_zh": reason_zh,
    }


def report_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for route in report["routes"]:
        items = route["unusable_structural_items"]
        cause_codes = ";".join(item["cause_code"] for item in items)
        reason = " | ".join(item["reason_zh"] for item in items)
        rows.append(
            {
                "route_id": route["route_id"],
                "throat_id": route["throat_id"],
                "pore_a": route["pore_a"],
                "pore_b": route["pore_b"],
                "connected": route["connected"],
                "connectivity_verdict": route["connectivity_verdict"],
                "skeleton_path_length_px": route["skeleton_path_length_px"],
                "usable_for_permeability_simulation": route[
                    "usable_for_permeability_simulation"
                ],
                "issue_count": route["issue_count"],
                "issue_cause_codes": cause_codes,
                "issue_reason_zh": reason,
            }
        )
    return rows
