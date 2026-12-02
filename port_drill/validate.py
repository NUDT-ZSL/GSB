"""Input validation, graph normalisation and event identifiability."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Graph:
    services: dict[str, dict[str, Any]] = field(default_factory=dict)
    service_order: list[str] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    edge_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    berths: dict[str, dict[str, Any]] = field(default_factory=dict)
    states: dict[str, dict[str, Any]] = field(default_factory=dict)
    regions: dict[str, dict[str, Any]] = field(default_factory=dict)
    windows: dict[str, dict[str, Any]] = field(default_factory=dict)
    rejections: list[dict[str, Any]] = field(default_factory=list)

    def window_of(self, service_id: str) -> dict[str, Any] | None:
        return self.windows.get(service_id)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def build_graph(registry: dict[str, Any], windows_doc: dict[str, Any]) -> Graph:
    """Validate the dependency registry + window constraints.

    Invalid records are collected into ``graph.rejections`` with a service /
    edge identifier and a machine-readable reason.  Rejected records never
    enter the推演 graph.
    """
    graph = Graph()

    for region in registry.get("region_catalog", []):
        rid = region.get("id")
        if rid:
            graph.regions[rid] = region

    for berth in registry.get("berths", []):
        bid = berth.get("id")
        if not bid:
            graph.rejections.append(
                {"code": "missing_berth_id", "target": "<berth>", "service_id": None,
                 "reason": "泊位登记缺少 id"}
            )
            continue
        if bid in graph.berths:
            graph.rejections.append(
                {"code": "duplicate_berth", "target": f"berth:{bid}", "service_id": None,
                 "reason": f"泊位标识 {bid} 重复登记"}
            )
            continue
        graph.berths[bid] = berth

    for state in registry.get("operation_states", []):
        sid = state.get("id")
        if not sid:
            graph.rejections.append(
                {"code": "missing_state_id", "target": "<state>", "service_id": None,
                 "reason": "作业状态登记缺少 id"}
            )
            continue
        if sid in graph.states:
            graph.rejections.append(
                {"code": "duplicate_state", "target": f"state:{sid}", "service_id": None,
                 "reason": f"作业状态标识 {sid} 重复登记"}
            )
            continue
        graph.states[sid] = state

    for service in registry.get("services", []):
        sid = service.get("id")
        if not sid or not isinstance(sid, str):
            graph.rejections.append(
                {"code": "missing_service_id", "target": "<service>", "service_id": None,
                 "reason": "服务节点缺少合法 id"}
            )
            continue
        if sid in graph.services:
            graph.rejections.append(
                {"code": "duplicate_service", "target": f"service:{sid}", "service_id": sid,
                 "reason": f"服务标识 {sid} 重复登记"}
            )
            continue
        grade = service.get("grade", 99)
        if not _is_int(grade) or grade < 1:
            graph.rejections.append(
                {"code": "invalid_grade", "target": f"service:{sid}", "service_id": sid,
                 "reason": f"业务等级 grade 必须是 >=1 的整数，实际为 {grade!r}"}
            )
        graph.services[sid] = service
        graph.service_order.append(sid)

    for raw_edge in registry.get("edges", []):
        edge_id = raw_edge.get("id") or f"EDGE-{len(graph.edges) + 1:03d}"
        upstream = raw_edge.get("upstream", raw_edge.get("from"))
        downstream = raw_edge.get("downstream", raw_edge.get("to"))
        trigger = raw_edge.get("trigger", {}) or {}
        threshold = trigger.get("threshold_ticks", raw_edge.get("threshold_ticks"))
        problems = []
        if not upstream or upstream not in graph.services:
            problems.append(f"上游服务 {upstream!r} 未在服务登记表中存在")
        if not downstream or downstream not in graph.services:
            problems.append(f"下游服务 {downstream!r} 未在服务登记表中存在")
        if not _is_int(threshold) or threshold < 0:
            problems.append(f"触发阈值 threshold_ticks 必须是非负整数，实际为 {threshold!r}")
        if edge_id in graph.edge_by_id:
            problems.append(f"依赖边标识 {edge_id} 重复")
        if problems:
            graph.rejections.append(
                {
                    "code": "invalid_dependency_edge",
                    "target": f"edge:{edge_id}",
                    "service_id": downstream if isinstance(downstream, str) else upstream,
                    "edge_id": edge_id,
                    "reason": "；".join(problems),
                }
            )
            continue
        edge = {
            "id": edge_id,
            "upstream": upstream,
            "downstream": downstream,
            "weight": float(raw_edge.get("weight", 1.0)),
            "threshold_ticks": int(threshold),
            "trigger_type": trigger.get("type", "upstream_outage_threshold"),
            "note": raw_edge.get("note", ""),
        }
        graph.edges.append(edge)
        graph.edge_by_id[edge_id] = edge

    seen_windows: set[str] = set()
    for window in windows_doc.get("windows", []):
        sid = window.get("service")
        start = window.get("start")
        end = window.get("end")
        window_id = window.get("window_id", f"W-{sid}")
        problems = []
        if not sid or sid not in graph.services:
            problems.append(f"窗口引用的服务 {sid!r} 不存在于依赖登记表")
        if not _is_int(start) or not _is_int(end):
            problems.append(f"窗口起止时刻必须是整数，实际 start={start!r} end={end!r}")
        else:
            if start == end:
                problems.append(f"窗口 {window_id} 区间零长（start=end={start}）")
            elif start > end:
                problems.append(f"窗口 {window_id} 起止无序（start={start} > end={end}）")
        if sid in seen_windows:
            problems.append(f"服务 {sid} 重复登记切换窗口")
        if problems:
            graph.rejections.append(
                {
                    "code": "invalid_window",
                    "target": f"window:{window_id}",
                    "service_id": sid if isinstance(sid, str) else None,
                    "reason": "；".join(problems),
                }
            )
            continue
        seen_windows.add(sid)
        graph.windows[sid] = {
            "window_id": window_id,
            "service": sid,
            "start": int(start),
            "end": int(end),
            "owner_team": window.get("owner_team", graph.services[sid].get("owner_team", "")),
        }

    for sid in graph.service_order:
        if sid not in graph.windows:
            graph.rejections.append(
                {
                    "code": "missing_window",
                    "target": f"service:{sid}",
                    "service_id": sid,
                    "reason": f"服务 {sid} 已登记但缺少允许切换窗口",
                }
            )

    return graph


def canonical_events(events_doc: dict[str, Any], plan: Any) -> list[dict[str, Any]]:
    """Sort events by (logical time, kind rank, event id lexicographic)."""
    if isinstance(events_doc, list):
        events = list(events_doc)
    else:
        events = list(events_doc.get("events", []))
    return sorted(
        events,
        key=lambda event: (
            int(event["time"]),
            plan.event_rank(event.get("kind", "")),
            str(event.get("id", "")),
        ),
    )


def diagnose_events(
    events: list[dict[str, Any]], graph: Graph
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split events into processable events and identifiability diagnostics.

    An event whose berth or operation state (or target service) is not
    recognisable in the dependency graph produces a diagnostic carrying the
    event id; that single event is aborted while all others still proceed.
    """
    processable: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    for event in events:
        event_id = str(event.get("id", "<unknown>"))
        missing: list[dict[str, str]] = []
        berth_id = event.get("berth_id")
        if berth_id is not None and berth_id not in graph.berths:
            missing.append(
                {"reference": "berth_id", "value": str(berth_id),
                 "reason": "泊位几何/泊位目录中不存在该泊位"}
            )
        state_id = event.get("state_id")
        if state_id is not None and state_id not in graph.states:
            missing.append(
                {"reference": "state_id", "value": str(state_id),
                 "reason": "船岸作业状态目录中不存在该作业状态"}
            )
        from_state = event.get("from_state_id")
        if from_state is not None and from_state not in graph.states:
            missing.append(
                {"reference": "from_state_id", "value": str(from_state),
                 "reason": "来源作业状态在状态目录中不存在"}
            )
        target = event.get("target_service")
        if target is not None and target not in graph.services:
            missing.append(
                {"reference": "target_service", "value": str(target),
                 "reason": "目标服务未在依赖登记表中存在"}
            )
        if missing:
            diagnostics.append(
                {
                    "event_id": event_id,
                    "time": event.get("time"),
                    "kind": event.get("kind"),
                    "code": "unrecognizable_reference",
                    "missing_references": missing,
                    "reason": "事件引用的泊位或作业状态在依赖图中不可识别，中止该事件的推演",
                    "action": "abort_this_event_only",
                    "other_events_continue": True,
                }
            )
        else:
            processable.append(event)
    return processable, diagnostics


def validation_summary(graph: Graph, registry: dict[str, Any], windows_doc: dict[str, Any],
                       events_doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "accepted" if not graph.rejections else "rejected_records",
        "rejection_count": len(graph.rejections),
        "rejections": graph.rejections,
        "counts": {
            "services": len(graph.services),
            "edges": len(graph.edges),
            "berths": len(graph.berths),
            "operation_states": len(graph.states),
            "windows": len(graph.windows),
            "events_total": len(events_doc.get("events", [])),
            "windows_declared": len(windows_doc.get("windows", [])),
            "registry_edges_declared": len(registry.get("edges", [])),
        },
        "rule": "存在拒绝项时，被拒绝的节点/边/窗口不进入推演；其余合法记录照常推演",
    }
