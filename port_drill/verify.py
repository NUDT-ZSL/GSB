"""Cross-check the main engine against the independent reference propagator."""

from __future__ import annotations

from typing import Any


def _main_boundaries(main_result: dict[str, Any], service: str) -> list[list[int | None]]:
    rows = main_result["interval_table"].get(service, {}).get("intervals", [])
    return [[row["first_affected"], row["last_recovered"]] for row in rows]


def compare_simulations(
    graph: Any, main_result: dict[str, Any], ref_result: dict[str, Any]
) -> dict[str, Any]:
    event_differences: list[dict[str, Any]] = []
    interval_differences: list[dict[str, Any]] = []
    moment_differences: list[dict[str, Any]] = []
    first_mismatch: dict[str, Any] | None = None

    main_by_event = {snap["event_id"]: snap for snap in main_result["event_snapshots"]}
    ref_by_event = {item["event_id"]: item for item in ref_result["event_affected"]}
    common_events = [
        event_id for event_id in main_by_event if event_id in ref_by_event
    ]
    common_events.sort(key=lambda eid: main_by_event[eid]["sequence_index"])

    for event_id in common_events:
        main_set = set(main_by_event[event_id]["affected_services"])
        ref_set = set(ref_by_event[event_id]["affected_services"])
        if main_set == ref_set:
            continue
        only_main = sorted(main_set - ref_set)
        only_ref = sorted(ref_set - main_set)
        differing_services = sorted(main_set ^ ref_set)
        service = differing_services[0]
        incoming_edges = [
            edge["id"] for edge in graph.edges if edge["downstream"] == service
        ]
        detail = {
            "stage": "event_affected_set",
            "event_id": event_id,
            "time": main_by_event[event_id]["time"],
            "service": service,
            "differing_services": differing_services,
            "only_in_main": only_main,
            "only_in_reference": only_ref,
            "related_dependency_edges": incoming_edges,
            "main_interval_boundaries": _main_boundaries(main_result, service),
            "reference_interval_boundaries": ref_result["boundaries"].get(service, []),
        }
        event_differences.append(detail)
        if first_mismatch is None:
            first_mismatch = detail

    for service in graph.service_order:
        main_bounds = _main_boundaries(main_result, service)
        ref_bounds = ref_result["boundaries"].get(service, [])
        if main_bounds == ref_bounds:
            continue
        incoming_edges = [
            {
                "edge_id": edge["id"],
                "upstream": edge["upstream"],
                "downstream": edge["downstream"],
                "threshold_ticks": edge["threshold_ticks"],
            }
            for edge in graph.edges
            if edge["downstream"] == service
        ]
        detail = {
            "stage": "merged_interval_table",
            "event_id": None,
            "service": service,
            "related_dependency_edges": incoming_edges,
            "main_interval_boundaries": main_bounds,
            "reference_interval_boundaries": ref_bounds,
            "boundary_diff": {
                "main_only": [b for b in main_bounds if b not in ref_bounds],
                "reference_only": [b for b in ref_bounds if b not in main_bounds],
            },
        }
        interval_differences.append(detail)
        if first_mismatch is None:
            first_mismatch = detail

    main_moments = {item["time"]: set(item["affected_services"])
                    for item in main_result.get("moment_affected", [])}
    ref_moments = {item["time"]: set(item["affected_services"])
                   for item in ref_result.get("moment_affected", [])}
    compared_moments = sorted(set(main_moments) & set(ref_moments))
    first_moment_mismatch: dict[str, Any] | None = None
    for moment in compared_moments:
        if main_moments[moment] == ref_moments[moment]:
            continue
        differing = sorted(main_moments[moment] ^ ref_moments[moment])
        service = differing[0] if differing else None
        detail = {
            "stage": "moment_affected_set",
            "event_id": None,
            "time": moment,
            "service": service,
            "differing_services": differing,
            "only_in_main": sorted(main_moments[moment] - ref_moments[moment]),
            "only_in_reference": sorted(ref_moments[moment] - main_moments[moment]),
            "related_dependency_edges": [
                edge["id"] for edge in graph.edges if edge["downstream"] == service
            ] if service else [],
        }
        moment_differences.append(detail)
        if first_moment_mismatch is None:
            first_moment_mismatch = detail

    match = (
        not event_differences
        and not interval_differences
        and not moment_differences
    )
    return {
        "match": match,
        "checked_event_count": len(common_events),
        "checked_service_count": len(graph.service_order),
        "checked_moment_count": len(compared_moments),
        "event_set_difference_count": len(event_differences),
        "interval_table_difference_count": len(interval_differences),
        "moment_set_difference_count": len(moment_differences),
        "first_mismatch": first_mismatch,
        "first_moment_mismatch": first_moment_mismatch,
        "event_differences": event_differences[:20],
        "interval_differences": interval_differences[:20],
        "moment_differences": moment_differences[:20],
        "cross_check_rule": "主流程增量状态机 vs 参考推进器逐事件前缀区间闭包/逐时刻全量重算",
    }
