"""独立逐跳重算参考实现（纯 Python，不依赖 NumPy、不复用主流程模块）。

从已装载的有效采样重新推导窗口指标、逐跳三态与端到端判定，
供 verify 阶段与主流程结果逐条比对，防止主流程实现偏差。
"""
from __future__ import annotations

import json
from typing import Any


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    pos = (len(ordered) - 1) * pct / 100.0
    lo = int(pos)
    frac = pos - lo
    if lo + 1 >= len(ordered):
        return round(ordered[-1], 3)
    return round(ordered[lo] * (1 - frac) + ordered[lo + 1] * frac, 3)


def recompute(cfg: dict[str, Any], loaded: dict[str, Any]) -> dict[str, Any]:
    th = cfg["thresholds"]
    n_windows = cfg["window"]["n_windows"]
    tick_ms = cfg["window"]["tick_seconds"] * 1000
    fail_limit = int(th["window_fail_count"])

    metrics: dict[tuple[str, int, int], dict[str, Any]] = {}
    for rec in loaded["samples"]:
        attempts = rec["attempts"]
        total = len(attempts)
        ok_rtt = [a["rtt_ms"] for a in attempts if a.get("ok") and a.get("rtt_ms") is not None]
        success = len(ok_rtt)
        fail_count = total - success
        loss_rate = fail_count / total if total else 1.0
        p50 = _percentile(ok_rtt, 50)
        p90 = _percentile(ok_rtt, 90)
        metrics[(rec["probe_id"], rec["hop"], rec["window"])] = {
            "fail_count": fail_count, "loss_rate": round(loss_rate, 6),
            "rtt_p90_ms": p90, "rtt_p50_ms": p50, "success": success}

    alive: dict[tuple[str, int], bool] = {
        (r["probe_id"], r["window"]): bool(r["alive"]) for r in loaded["heartbeats"]}

    def severity(pid: str, hop: int, window: int) -> str:
        m = metrics.get((pid, hop, window), {"fail_count": 0, "loss_rate": 1.0,
                                             "rtt_p90_ms": None, "success": 0})
        if m["fail_count"] >= fail_limit:
            if m["success"] == 0 or (m["rtt_p90_ms"] is not None
                                     and m["rtt_p90_ms"] >= float(th["latency_p90_interrupted_ms"])):
                return "interrupted"
            return "degraded"
        if m["loss_rate"] >= float(th["window_loss_rate_degraded"]):
            return "degraded"
        if m["rtt_p90_ms"] is not None and m["rtt_p90_ms"] >= float(th["latency_p90_degraded_ms"]):
            return "degraded"
        return "available"

    def run_state_machine(pid: str, hop: int) -> list[str]:
        state = "available"
        int_s = deg_s = ok_s = 0
        out: list[str] = []
        for window in range(n_windows):
            if not alive.get((pid, window), True):
                state = "probe_unreachable"
                int_s = deg_s = ok_s = 0
                out.append(state)
                continue
            sev = severity(pid, hop, window)
            if sev == "interrupted":
                int_s += 1
                deg_s = ok_s = 0
            elif sev == "degraded":
                deg_s += 1
                int_s = ok_s = 0
            else:
                ok_s += 1
                int_s = deg_s = 0
            if state == "probe_unreachable":
                state = sev
            elif state == "available":
                if int_s >= int(th["interrupt_enter_streak"]):
                    state = "interrupted"
                elif deg_s >= int(th["degraded_enter_streak"]):
                    state = "degraded"
            elif state == "degraded":
                if int_s >= int(th["interrupt_enter_streak"]):
                    state = "interrupted"
                elif ok_s >= int(th["recover_streak"]):
                    state = "available"
            elif state == "interrupted":
                if ok_s >= int(th["recover_streak"]):
                    state = "available"
                elif deg_s >= int(th["degraded_enter_streak"]):
                    state = "degraded"
            out.append(state)
        return out

    decisions: list[dict[str, Any]] = []
    for probe in cfg["probes"]:
        pid = probe["probe_id"]
        per_hop = {hop: run_state_machine(pid, hop) for hop in probe["path"]}
        for window in range(n_windows):
            states = {hop: per_hop[hop][window] for hop in probe["path"]}
            if all(s == "probe_unreachable" for s in states.values()):
                e2e, boundary = "probe_unreachable", None
            else:
                int_hops = [h for h in probe["path"] if states[h] == "interrupted"]
                if int_hops:
                    e2e, boundary = "interrupted", int_hops[0]
                elif any(s == "degraded" for s in states.values()):
                    e2e, boundary = "degraded", None
                else:
                    e2e, boundary = "available", None
            decisions.append({"probe_id": pid, "window": window,
                              "end_to_end_state": e2e, "boundary_hop": boundary,
                              "logical_time_ms": window * tick_ms})
    return {"reference_end_to_end": decisions,
            "reference_health": {p["probe_id"]: {h: run_state_machine(p["probe_id"], h)
                                                 for h in p["path"]}
                                 for p in cfg["probes"]}}
