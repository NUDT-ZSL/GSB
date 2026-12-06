"""业务要求 2/8：全量运行、受影响窗口增量重算与逐会话差异比对。"""
from __future__ import annotations

from .catalog import load_catalog
from .matcher import match_window
from .windows import (cut_windows, feasibility_matrix, overlaps,
                      project_nodes, project_sessions)


def _horizon(catalog):
    ends = [s["desired_end"] for s in catalog["sessions"]]
    ends += [e["time"] + 1 for e in catalog["link_events"]]
    return max(ends) if ends else 1


def run_full(catalog):
    """全量重算：逐窗口投影、可行性矩阵、贪心匹配与占用账目。"""
    windows = cut_windows(catalog["link_events"], _horizon(catalog))
    out_windows = []
    for win in windows:
        sessions = project_sessions(catalog, win)
        nodes = project_nodes(catalog, win)
        result = match_window(win, sessions, nodes)
        out_windows.append({
            "window": win,
            "active_sessions": [s["session_id"] for s in sessions],
            "active_nodes": [n["node_id"] for n in nodes],
            "feasibility": feasibility_matrix(sessions, nodes, win),
            "matches": result["matches"],
            "fallbacks": result["fallbacks"],
            "unmatched": result["unmatched"],
            "ledger": result["ledger"],
            "link_remaining_kbps": result["link_remaining_kbps"],
        })
    return {"windows": out_windows}


def affected_windows(catalog, changed_session_ids, changed_node_ids, windows):
    """定位变更影响的窗口：变更会话时段或变更节点可服务时段覆盖的窗口。"""
    intervals = [[s["desired_start"], s["desired_end"]]
                 for s in catalog["sessions"] if s["session_id"] in changed_session_ids]
    for node in catalog["nodes"]:
        if node["node_id"] in changed_node_ids:
            intervals += [[w["start"], w["end"]] for w in node["service_windows"]]
    affected = []
    for win in windows:
        if any(overlaps(a, b, win["start"], win["end"]) for a, b in intervals):
            affected.append(win["window_id"])
    return affected


def run_incremental(catalog, changed_session_ids, changed_node_ids):
    """仅重算受影响窗口，并与全量重算逐会话比对差异。"""
    full = run_full(catalog)
    windows = [w["window"] for w in full["windows"]]
    affected = affected_windows(catalog, set(changed_session_ids),
                                set(changed_node_ids), windows)
    recomputed = {}
    for w in full["windows"]:
        if w["window"]["window_id"] in affected:
            win = w["window"]
            recomputed[win["window_id"]] = match_window(
                win, project_sessions(catalog, win), project_nodes(catalog, win))
    diffs = []
    for w in full["windows"]:
        wid = w["window"]["window_id"]
        if wid not in recomputed:
            continue
        full_match = {m["session_id"]: m["node_id"] for m in w["matches"]}
        incr_match = {m["session_id"]: m["node_id"] for m in recomputed[wid]["matches"]}
        for sid in sorted(set(full_match) | set(incr_match)):
            if full_match.get(sid) != incr_match.get(sid):
                diffs.append({"window_id": wid, "session_id": sid,
                              "full_node": full_match.get(sid),
                              "incremental_node": incr_match.get(sid)})
    return {"affected_windows": affected, "recomputed": recomputed,
            "session_diffs": diffs, "full_result": full}


def load_and_run(data_dir):
    catalog, errors, provenance = load_catalog(data_dir)
    result = run_full(catalog)
    result["load_errors"] = errors
    result["provenance"] = provenance
    return result
