"""沿路径自下而上传播逐跳健康态，推导端到端链路判定。

路径顺序按跳号升序（自探针侧向上游核心）；首个中断跳即分界跳，
上游中断而下游仍偶有应答时保留矛盾证据并维持该分界。
"""
from __future__ import annotations

from typing import Any

from gsb.health import HEALTHY, DEGRADED, INTERRUPTED, PROBE_DEAD


def decide_end_to_end(cfg: dict[str, Any], health: dict[str, Any]) -> dict[str, Any]:
    tick_ms = int(cfg["window"]["tick_seconds"]) * 1000
    n_windows = int(cfg["window"]["n_windows"])
    series = health["health_series"]
    table: list[dict[str, Any]] = []

    for probe in cfg["probes"]:
        pid = probe["probe_id"]
        path = list(probe["path"])
        for window in range(n_windows):
            hop_evidence: dict[int, dict[str, Any]] = {}
            states: dict[int, str] = {}
            for hop in path:
                point = series[pid][hop][window]
                states[hop] = point["state"]
                hop_evidence[hop] = {
                    "state": point["state"],
                    "alive": point["alive"],
                    "fail_count": point["metrics"]["fail_count"],
                    "success": point["metrics"]["success"],
                    "loss_rate": point["metrics"]["loss_rate"],
                    "rtt_p90_ms": point["metrics"]["rtt_p90_ms"],
                }
            if all(states[h] == PROBE_DEAD for h in path):
                e2e_state = PROBE_DEAD
                boundary_hop = None
                contradiction = False
                downstream_replies: list[dict[str, Any]] = []
            else:
                interrupted_hops = [h for h in path if states[h] == INTERRUPTED]
                degraded_hops = [h for h in path if states[h] == DEGRADED]
                boundary_hop = interrupted_hops[0] if interrupted_hops else None
                # 矛盾采样：分界跳（含其上游）中断后，下游仍有成功应答
                downstream_replies = []
                if boundary_hop is not None:
                    for hop in path:
                        if hop > boundary_hop and hop_evidence[hop]["success"] > 0:
                            downstream_replies.append({
                                "hop": hop, "success": hop_evidence[hop]["success"],
                                "loss_rate": hop_evidence[hop]["loss_rate"],
                            })
                contradiction = bool(downstream_replies)
                if boundary_hop is not None:
                    e2e_state = INTERRUPTED
                elif degraded_hops:
                    e2e_state = DEGRADED
                else:
                    e2e_state = HEALTHY
            table.append({
                "probe_id": pid, "subnet": probe["subnet"], "window": window,
                "logical_time_ms": window * tick_ms,
                "end_to_end_state": e2e_state,
                "boundary_hop": boundary_hop,
                "contradictory_downstream_replies": contradiction,
                "downstream_reply_evidence": downstream_replies,
                "hop_evidence": hop_evidence,
            })

    # 逐探针的矛盾分界结论（只保留出现矛盾的窗口，便于直接核对）
    contradictions = [row for row in table if row["contradictory_downstream_replies"]]
    return {"end_to_end_table": table, "contradictions": contradictions}
