"""业务要求 3/4/5/6：窗口内贪心匹配、竞争回退、占用账目与不可匹配诊断。"""
from __future__ import annotations

import numpy as np

from .catalog import MIN_TIER_BITRATE_KBPS, TIER_INDEX
from .windows import static_failures


def _dynamic_failures(session, node, occ, link_remaining):
    """动态约束：节点带宽余量、并发上限、链路窗口剩余带宽。"""
    failures = []
    bw_rem = node["uplink_bandwidth_kbps"] - occ["bitrate_kbps"]
    if occ["bitrate_kbps"] + session["bitrate_kbps"] > node["uplink_bandwidth_kbps"]:
        failures.append({
            "constraint": "node_bandwidth",
            "detail": {"required_kbps": session["bitrate_kbps"],
                       "remaining_kbps": bw_rem,
                       "shortfall_kbps": session["bitrate_kbps"] - bw_rem},
        })
    if occ["count"] + 1 > node["max_sessions"]:
        failures.append({
            "constraint": "node_concurrency",
            "detail": {"max_sessions": node["max_sessions"], "current_sessions": occ["count"]},
        })
    if session["bitrate_kbps"] > link_remaining:
        failures.append({
            "constraint": "link_bandwidth",
            "detail": {"required_kbps": session["bitrate_kbps"],
                       "remaining_kbps": link_remaining,
                       "shortfall_kbps": session["bitrate_kbps"] - link_remaining},
        })
    return failures


def _node_deltas(session, node, occ, link_remaining):
    """该节点在各项约束上的差量数值，用于不可匹配诊断。"""
    bw_rem = node["uplink_bandwidth_kbps"] - occ["bitrate_kbps"]
    return {
        "node_id": node["node_id"],
        "codec_missing": session["codec"] not in node["codecs"],
        "tier_gap": max(0, TIER_INDEX[session["resolution_tier"]]
                        - TIER_INDEX[node["max_resolution_tier"]]),
        "encryption_missing": bool(session["encryption_required"]
                                   and not node["encryption_supported"]),
        "bandwidth_shortfall_kbps": max(0, session["bitrate_kbps"] - bw_rem),
        "concurrency_overflow": max(0, occ["count"] + 1 - node["max_sessions"]),
        "link_shortfall_kbps": max(0, session["bitrate_kbps"] - link_remaining),
    }


def _diagnose(session, window, nodes, occupancy, link_remaining, per_node_failures):
    """业务要求 6：按四类原因给出缺失条件，并列出最接近可行节点的差量。"""
    codec_ok = [n for n in nodes if session["codec"] in n["codecs"]]
    if not codec_ok:
        reason = "codec_unsupported"
        missing = {
            "required_codec": session["codec"],
            "available_codecs": sorted({c for n in nodes for c in n["codecs"]}),
        }
    else:
        window_ok = [n for n in codec_ok
                     if not any(f["constraint"] == "service_window"
                                for f in per_node_failures[n["node_id"]])]
        if not window_ok:
            reason = "window_expired"
            missing = {
                "session_interval": [session["desired_start"], session["desired_end"]],
                "window": [window["start"], window["end"]],
                "node_service_windows": {n["node_id"]: [[w["start"], w["end"]]
                                                        for w in n["service_windows"]]
                                         for n in codec_ok},
            }
        else:
            bw_blocked = all(any(f["constraint"] in ("node_bandwidth", "link_bandwidth")
                                 for f in per_node_failures[n["node_id"]])
                             for n in window_ok)
            if bw_blocked:
                reason = "bandwidth_insufficient"
                missing = {"required_kbps": session["bitrate_kbps"],
                           "per_node_remaining_kbps": {
                               n["node_id"]: n["uplink_bandwidth_kbps"]
                               - occupancy[n["node_id"]]["bitrate_kbps"]
                               for n in window_ok},
                           "link_remaining_kbps": link_remaining}
            else:
                reason = "concurrency_full"
                missing = {"per_node_sessions": {
                    n["node_id"]: {"current": occupancy[n["node_id"]]["count"],
                                   "max": n["max_sessions"]} for n in window_ok}}
    deltas = [_node_deltas(session, n, occupancy[n["node_id"]], link_remaining)
              for n in nodes]
    deltas.sort(key=lambda d: (d["codec_missing"] + d["encryption_missing"]
                               + (d["tier_gap"] > 0) + (d["concurrency_overflow"] > 0)
                               + (d["bandwidth_shortfall_kbps"] > 0),
                               d["bandwidth_shortfall_kbps"], d["node_id"]))
    return {
        "session_id": session["session_id"],
        "window_id": window["window_id"],
        "reason": reason,
        "missing_condition": missing,
        "closest_node": deltas[0] if deltas else None,
        "node_deltas": deltas,
    }


def match_window(window, sessions, nodes):
    """业务要求 3/4：按码率降序、开始时刻升序贪心匹配，竞争冲突时回退次优节点。"""
    occupancy = {n["node_id"]: {"count": 0, "bitrate_kbps": 0} for n in nodes}
    link_remaining = window["available_bandwidth_kbps"]
    order = sorted(sessions, key=lambda s: (-s["bitrate_kbps"],
                                            s["desired_start"], s["session_id"]))
    matches, fallbacks, unmatched = [], [], []
    for rank, sess in enumerate(order):
        candidates = []
        for node in nodes:
            sf = static_failures(sess, node, window)
            candidates.append((node, sf))
        feasible = sorted(((n, f) for n, f in candidates if not f),
                          key=lambda nf: (nf[0]["hop_distance"], nf[0]["node_id"]))
        per_node_failures = {n["node_id"]: list(f) for n, f in candidates}
        placed, first_dynamic_fail = None, None
        for node, _ in feasible:
            dyn = _dynamic_failures(sess, node, occupancy[node["node_id"]], link_remaining)
            per_node_failures[node["node_id"]].extend(dyn)
            if not dyn:
                placed = node
                break
            if first_dynamic_fail is None:
                first_dynamic_fail = (node, dyn)
        if placed is None:
            unmatched.append(_diagnose(sess, window, nodes, occupancy,
                                       link_remaining, per_node_failures))
            continue
        occ = occupancy[placed["node_id"]]
        occ["count"] += 1
        occ["bitrate_kbps"] += sess["bitrate_kbps"]
        link_remaining -= sess["bitrate_kbps"]
        matches.append({
            "session_id": sess["session_id"],
            "node_id": placed["node_id"],
            "window_id": window["window_id"],
            "bitrate_kbps": sess["bitrate_kbps"],
            "order_basis": {"rank": rank, "bitrate_kbps": sess["bitrate_kbps"],
                            "desired_start": sess["desired_start"]},
        })
        preferred = feasible[0][0] if feasible else None
        if preferred is not None and placed["node_id"] != preferred["node_id"]:
            trigger = first_dynamic_fail[1] if first_dynamic_fail else []
            fallbacks.append({
                "session_id": sess["session_id"],
                "window_id": window["window_id"],
                "from_node": preferred["node_id"],
                "to_node": placed["node_id"],
                "trigger_constraints": [f["constraint"] for f in trigger],
                "trigger_detail": [f["detail"] for f in trigger],
                "extra_hops": placed["hop_distance"] - preferred["hop_distance"],
            })
    ledger = build_ledger(window, nodes, matches)
    return {"matches": matches, "fallbacks": fallbacks,
            "unmatched": unmatched, "ledger": ledger,
            "link_remaining_kbps": link_remaining}


def build_ledger(window, nodes, matches):
    """业务要求 5：逐节点逐时段占用账目，数值可由已匹配会话逐条累加复现。"""
    rows = []
    for node in nodes:
        node_matches = [m for m in matches if m["node_id"] == node["node_id"]]
        bitrates = np.array([m["bitrate_kbps"] for m in node_matches], dtype=np.int64)
        used_bw = int(bitrates.sum())
        used_conc = int(bitrates.size)
        rem_bw = node["uplink_bandwidth_kbps"] - used_bw
        rem_conc = node["max_sessions"] - used_conc
        flags = []
        if rem_bw == 0 or rem_conc == 0:
            flags.append("saturated")
        if 0 < rem_bw < MIN_TIER_BITRATE_KBPS:
            flags.append("below_single_tier_bitrate")
        rows.append({
            "node_id": node["node_id"],
            "window_id": window["window_id"],
            "matched_sessions": [m["session_id"] for m in node_matches],
            "session_count": used_conc,
            "used_bandwidth_kbps": used_bw,
            "max_sessions": node["max_sessions"],
            "uplink_bandwidth_kbps": node["uplink_bandwidth_kbps"],
            "remaining_sessions": rem_conc,
            "remaining_bandwidth_kbps": rem_bw,
            "within_limits": bool(used_conc <= node["max_sessions"]
                                  and used_bw <= node["uplink_bandwidth_kbps"]),
            "flags": flags,
        })
    return rows
