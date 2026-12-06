"""故障跳段归因、设备静默映射与链路健康汇总。

类别：probe_anomaly（探针侧异常）/ local_outage（局部中断）/
upstream_propagation（上游传播）；降级跳段单独输出 local_degradation 候选。
"""
from __future__ import annotations

from typing import Any

from gsb.health import HEALTHY, DEGRADED, INTERRUPTED, PROBE_DEAD


def _segments(windows: list[int]) -> list[dict[str, int]]:
    if not windows:
        return []
    out: list[dict[str, int]] = []
    start = prev = windows[0]
    for w in windows[1:]:
        if w == prev + 1:
            prev = w
            continue
        out.append({"start_window": start, "end_window": prev})
        start = prev = w
    out.append({"start_window": start, "end_window": prev})
    return out


def _overlap(a: dict[str, int], b: dict[str, int]) -> bool:
    return not (a["end_window"] < b["start_window"] or b["end_window"] < a["start_window"])


def attribute(cfg: dict[str, Any], health: dict[str, Any],
              propagation: dict[str, Any]) -> dict[str, Any]:
    n_windows = int(cfg["window"]["n_windows"])
    tick = int(cfg["window"]["tick_seconds"])
    majority_ratio = float(cfg["thresholds"]["majority_ratio"])
    series = health["health_series"]
    probes_by_subnet: dict[str, list[str]] = {}
    probe_cfg = {p["probe_id"]: p for p in cfg["probes"]}
    for pid, probe in probe_cfg.items():
        probes_by_subnet.setdefault(probe["subnet"], []).append(pid)

    # --- 探针自身心跳缺失识别 ---
    probe_anomalies: list[dict[str, Any]] = []
    dead_windows: dict[str, list[int]] = {}
    for pid, probe in probe_cfg.items():
        dead: list[int] = []
        missing_count = 0
        for window in range(n_windows):
            alive = series[pid][probe["path"][0]][window]["alive"]
            if not alive:
                dead.append(window)
                missing_count += 1
        dead_windows[pid] = dead
        for seg in _segments(dead):
            probe_anomalies.append({
                "category": "probe_anomaly",
                "probe_id": pid, "subnet": probe["subnet"],
                "start_window": seg["start_window"], "end_window": seg["end_window"],
                "start_logical_time_ms": seg["start_window"] * tick * 1000,
                "duration_windows": seg["end_window"] - seg["start_window"] + 1,
                "evidence": {
                    "missing_heartbeat_windows": seg["end_window"] - seg["start_window"] + 1,
                    "tolerance_windows": cfg["window"]["heartbeat_gap_tolerance_windows"],
                    "all_hop_states": PROBE_DEAD,
                },
            })

    # --- 网段 x 跳：多数探针状态投票 ---
    vote_grid: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for subnet, pids in probes_by_subnet.items():
        for hop in {h for pid in pids for h in probe_cfg[pid]["path"]}:
            rows: list[dict[str, Any]] = []
            for window in range(n_windows):
                alive_pids = [pid for pid in pids
                              if series[pid][hop][window]["alive"]
                              and series[pid][hop][window]["state"] != PROBE_DEAD]
                states = {pid: series[pid][hop][window]["state"] for pid in alive_pids}
                alive_total = len(alive_pids)
                int_n = sum(1 for s in states.values() if s == INTERRUPTED)
                deg_n = sum(1 for s in states.values() if s == DEGRADED)
                rows.append({
                    "window": window,
                    "alive_probes": sorted(alive_pids),
                    "alive_probe_count": alive_total,
                    "interrupted_probe_count": int_n,
                    "degraded_probe_count": deg_n,
                    "interrupted_majority": alive_total > 0 and int_n / alive_total > majority_ratio,
                    "degraded_majority": alive_total > 0 and deg_n / alive_total > majority_ratio,
                    "per_probe_state": states,
                })
            vote_grid[(subnet, hop)] = rows

    outage_candidates: list[dict[str, Any]] = []
    degradation_candidates: list[dict[str, Any]] = []
    for (subnet, hop), rows in vote_grid.items():
        int_segments = _segments([r["window"] for r in rows if r["interrupted_majority"]])
        deg_segments = _segments([r["window"] for r in rows if r["degraded_majority"]])
        upstream_int = [seg for up_hop in sorted({h for (sn, h) in vote_grid if sn == subnet and h < hop})
                        for seg in _segments([r["window"] for r in vote_grid[(subnet, up_hop)]
                                              if r["interrupted_majority"]])]
        for seg in int_segments:
            covered = sum(1 for up in upstream_int if _overlap(seg, up))
            boundary = next((up for up in upstream_int if _overlap(seg, up)), None)
            witness_rows = [r for r in rows if seg["start_window"] <= r["window"] <= seg["end_window"]]
            witnesses = sorted({pid for r in witness_rows
                                for pid, st in r["per_probe_state"].items()
                                if st == INTERRUPTED})
            if covered:
                category = "upstream_propagation"
            elif len(witnesses) <= 1:
                category = "probe_anomaly"
            else:
                category = "local_outage"
            outage_candidates.append({
                "category": category,
                "subnet": subnet, "hop": hop,
                "start_window": seg["start_window"], "end_window": seg["end_window"],
                "start_logical_time_ms": seg["start_window"] * tick * 1000,
                "duration_windows": seg["end_window"] - seg["start_window"] + 1,
                "evidence": {
                    "witness_probes": witnesses,
                    "witness_count": len(witnesses),
                    "majority_ratio_threshold": majority_ratio,
                    "upstream_boundary_hop": boundary["start_window"] if boundary else None,
                    "upstream_segment": boundary,
                    "covered_by_upstream_windows": covered,
                    "vote_rows": witness_rows,
                },
            })
        for seg in deg_segments:
            witness_rows = [r for r in rows if seg["start_window"] <= r["window"] <= seg["end_window"]]
            witnesses = sorted({pid for r in witness_rows
                                for pid, st in r["per_probe_state"].items()
                                if st == DEGRADED})
            degradation_candidates.append({
                "category": "local_degradation",
                "subnet": subnet, "hop": hop,
                "start_window": seg["start_window"], "end_window": seg["end_window"],
                "start_logical_time_ms": seg["start_window"] * tick * 1000,
                "duration_windows": seg["end_window"] - seg["start_window"] + 1,
                "evidence": {"witness_probes": witnesses, "witness_count": len(witnesses),
                             "vote_rows": witness_rows},
            })

    # --- 升级停滞设备识别与故障跳段映射 ---
    stall_windows = int(cfg["thresholds"]["device_stall_windows"])
    events_by_device: dict[str, list[dict[str, Any]]] = {}
    # 装载后的有效事件由调用方挂在 cfg 上（pipeline 注入）
    for rec in cfg.get("_valid_events", []):
        events_by_device.setdefault(rec["device_id"], []).append(rec)

    affected_devices: list[dict[str, Any]] = []
    for dev in cfg["ground_truth"]["device_silence"]:
        dev_events = sorted(events_by_device.get(dev["device_id"], []),
                            key=lambda r: (r["window"], r["state"]))
        states = [e["state"] for e in dev_events]
        last_event_window = dev_events[-1]["window"] if dev_events else None
        completed = "COMPLETED" in states
        stall_base = last_event_window
        stalled = (not completed and stall_base is not None
                   and (n_windows - 1 - stall_base) >= stall_windows)
        if not stalled:
            continue
        onset = stall_base + 1
        onset_span = {"start_window": onset, "end_window": n_windows - 1}
        matched_outage = next((c for c in outage_candidates
                               if c["subnet"] == dev["subnet"] and _overlap(c, onset_span)), None)
        matched_deg = next((c for c in degradation_candidates
                            if c["subnet"] == dev["subnet"] and _overlap(c, onset_span)), None)
        if matched_outage is not None and matched_outage["category"] in ("local_outage",
                                                                          "upstream_propagation"):
            disposition = "link_caused"
        else:
            disposition = "device_side_suspect"
        affected_devices.append({
            "device_id": dev["device_id"], "ip": dev["ip"], "subnet": dev["subnet"],
            "last_event_window": last_event_window,
            "stall_onset_window": onset,
            "stall_onset_logical_time_ms": onset * tick * 1000,
            "disposition": disposition,
            "linked_outage_candidate": None if matched_outage is None else {
                "hop": matched_outage["hop"], "category": matched_outage["category"],
                "start_window": matched_outage["start_window"],
                "end_window": matched_outage["end_window"],
                "witness_probes": matched_outage["evidence"]["witness_probes"],
            },
            "linked_degradation_candidate": None if matched_deg is None else {
                "hop": matched_deg["hop"], "start_window": matched_deg["start_window"],
                "end_window": matched_deg["end_window"],
            },
            "note": "存在中断跳段覆盖静默区间，判为链路原因"
            if disposition == "link_caused"
            else "无中断跳段覆盖（或仅降级/探针异常），无法排除设备侧升级失败",
        })

    # --- 按网段分组的建议排查顺序 ---
    priority = {"local_outage": 0, "upstream_propagation": 1, "local_degradation": 2,
                "probe_anomaly": 3}
    remediation_order: dict[str, list[dict[str, Any]]] = {}
    for subnet in probes_by_subnet:
        items = [c for c in outage_candidates + degradation_candidates if c["subnet"] == subnet]
        items.sort(key=lambda c: (priority.get(c["category"], 9), c["start_window"], c["hop"]))
        remediation_order[subnet] = [
            {"hop": c["hop"], "category": c["category"],
             "start_window": c["start_window"], "end_window": c["end_window"],
             "action": _action(c["category"])}
            for c in items
        ]

    # --- 网段 x 跳段汇总 ---
    summaries: list[dict[str, Any]] = []
    for (subnet, hop), rows in sorted(vote_grid.items()):
        durations = {HEALTHY: 0, DEGRADED: 0, INTERRUPTED: 0, PROBE_DEAD: 0}
        for r in rows:
            if r["interrupted_majority"]:
                durations[INTERRUPTED] += 1
            elif r["degraded_majority"]:
                durations[DEGRADED] += 1
            elif r["alive_probe_count"] == 0:
                durations[PROBE_DEAD] += 1
            else:
                durations[HEALTHY] += 1
        hop_candidates = [c for c in outage_candidates + degradation_candidates
                          if c["subnet"] == subnet and c["hop"] == hop]
        affected = [d["device_id"] for d in affected_devices
                    if d["subnet"] == subnet and d["disposition"] == "link_caused"
                    and (d["linked_outage_candidate"] or {}).get("hop") == hop]
        summaries.append({
            "subnet": subnet, "hop": hop,
            "duration_windows": durations,
            "duration_logical_ms": {k: v * tick * 1000 for k, v in durations.items()},
            "transition_count": len([c for c in health["transitions"]
                                     if probe_cfg[c["probe_id"]]["subnet"] == subnet
                                     and c["hop"] == hop]),
            "candidate_count": len(hop_candidates),
            "affected_device_count": len(affected),
            "affected_devices": affected,
        })

    return {
        "probe_anomalies": probe_anomalies,
        "outage_candidates": outage_candidates,
        "degradation_candidates": degradation_candidates,
        "affected_devices": affected_devices,
        "remediation_order": remediation_order,
        "subnet_hop_summaries": summaries,
        "vote_grid": {f"{sn}|hop{hop}": rows for (sn, hop), rows in vote_grid.items()},
    }


def _action(category: str) -> str:
    return {
        "local_outage": "优先调度链路排查该跳设备与链路，暂缓固件回滚",
        "upstream_propagation": "先排查上游分界跳，本跳跟随恢复即可",
        "local_degradation": "排查拥塞/排队，结合时延分位评估是否扩容",
        "probe_anomaly": "现场检修探针进程与心跳通道，不据此回滚固件",
    }.get(category, "人工复核")
