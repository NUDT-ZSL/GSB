"""业务要求 2：按逻辑时刻把链路带宽骤降/恢复切分为链路窗口，
并把会话需求与节点能力投影到每个窗口内做逐项可行性判定。
"""
from __future__ import annotations

from .catalog import TIER_INDEX


def cut_windows(link_events, horizon):
    """把链路事件切分为带起止时刻的窗口；窗口带宽取窗口起点事件的取值。"""
    events = sorted(link_events, key=lambda e: e["time"])
    windows = []
    if not events:
        return [{"window_id": "w0", "start": 0, "end": horizon,
                 "available_bandwidth_kbps": 0}]
    for idx, ev in enumerate(events):
        end = events[idx + 1]["time"] if idx + 1 < len(events) else max(horizon, ev["time"] + 1)
        windows.append({
            "window_id": "w%d" % idx,
            "start": ev["time"],
            "end": end,
            "available_bandwidth_kbps": ev["available_bandwidth_kbps"],
        })
    return windows


def overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end and b_start < a_end


def project_sessions(catalog, window):
    return [s for s in catalog["sessions"]
            if overlaps(s["desired_start"], s["desired_end"], window["start"], window["end"])]


def project_nodes(catalog, window):
    return [n for n in catalog["nodes"]
            if any(overlaps(w["start"], w["end"], window["start"], window["end"])
                   for w in n["service_windows"])]


def static_failures(session, node, window):
    """逐项静态约束判定，返回带数值说明的不满足项列表（空列表表示全部满足）。"""
    failures = []
    if session["codec"] not in node["codecs"]:
        failures.append({
            "constraint": "codec",
            "detail": {"required": session["codec"], "supported": node["codecs"]},
        })
    if TIER_INDEX[session["resolution_tier"]] > TIER_INDEX[node["max_resolution_tier"]]:
        failures.append({
            "constraint": "resolution_tier",
            "detail": {"required": session["resolution_tier"],
                       "max_supported": node["max_resolution_tier"]},
        })
    if session["encryption_required"] and not node["encryption_supported"]:
        failures.append({
            "constraint": "encryption",
            "detail": {"required": True, "supported": False},
        })
    covered = any(
        overlaps(session["desired_start"], session["desired_end"], w["start"], w["end"])
        for w in node["service_windows"])
    if not covered:
        failures.append({
            "constraint": "service_window",
            "detail": {"session_interval": [session["desired_start"], session["desired_end"]],
                       "node_service_windows": [[w["start"], w["end"]]
                                                for w in node["service_windows"]]},
        })
    return failures


def feasibility_matrix(sessions, nodes, window):
    """逐窗口逐会话输出可行节点集合与逐项不满足的数值说明（仅静态约束）。"""
    matrix = []
    for sess in sessions:
        feasible, failures = [], {}
        for node in nodes:
            fl = static_failures(sess, node, window)
            if fl:
                failures[node["node_id"]] = fl
            else:
                feasible.append(node["node_id"])
        matrix.append({
            "session_id": sess["session_id"],
            "window_id": window["window_id"],
            "feasible_nodes": feasible,
            "failures": failures,
        })
    return matrix
