"""逐窗口指标计算与逐跳健康态判定。

NumPy 向量化计算窗口丢包率、失败次数与 P50/P90 分位时延；
以连续失败计数与延迟分位阈值联合驱动可用/降级/中断三态状态机。
"""
from __future__ import annotations

from typing import Any

import numpy as np

HEALTHY = "available"
DEGRADED = "degraded"
INTERRUPTED = "interrupted"
PROBE_DEAD = "probe_unreachable"


def window_metric(attempts: list[dict[str, Any]], thresholds: dict[str, Any]) -> dict[str, Any]:
    ok = np.array([1 if a.get("ok") else 0 for a in attempts], dtype=np.int8)
    rtts = np.array([a["rtt_ms"] for a in attempts if a.get("ok") and a.get("rtt_ms") is not None],
                    dtype=np.float64)
    total = int(ok.size)
    success = int(ok.sum())
    fail_count = total - success
    loss_rate = round(fail_count / total, 6) if total else 1.0
    if rtts.size:
        p50 = round(float(np.percentile(rtts, 50)), 3)
        p90 = round(float(np.percentile(rtts, 90)), 3)
        rtt_max = round(float(rtts.max()), 3)
        rtt_mean = round(float(rtts.mean()), 3)
    else:
        p50 = p90 = rtt_max = rtt_mean = None
    window_failed = fail_count >= int(thresholds["window_fail_count"])
    return {
        "attempts": total, "success": success, "fail_count": fail_count,
        "loss_rate": loss_rate, "rtt_p50_ms": p50, "rtt_p90_ms": p90,
        "rtt_mean_ms": rtt_mean, "rtt_max_ms": rtt_max, "window_failed": window_failed,
    }


def _severity(metric: dict[str, Any], thresholds: dict[str, Any]) -> str:
    """单窗口严重度：中断 / 降级 / 可用。"""
    fail_count = metric["fail_count"]
    if fail_count >= int(thresholds["window_fail_count"]):
        p90 = metric["rtt_p90_ms"]
        if metric["success"] == 0 or (p90 is not None and p90 >= float(thresholds["latency_p90_interrupted_ms"])):
            return INTERRUPTED
        return DEGRADED
    p90 = metric["rtt_p90_ms"]
    degraded = (metric["loss_rate"] >= float(thresholds["window_loss_rate_degraded"]))
    if p90 is not None and p90 >= float(thresholds["latency_p90_degraded_ms"]):
        degraded = True
    return DEGRADED if degraded else HEALTHY


def evaluate(cfg: dict[str, Any], loaded: dict[str, Any]) -> dict[str, Any]:
    thresholds = cfg["thresholds"]
    n_windows = int(cfg["window"]["n_windows"])
    probes = {p["probe_id"]: p for p in cfg["probes"]}
    enter_int = int(thresholds["interrupt_enter_streak"])
    enter_deg = int(thresholds["degraded_enter_streak"])
    recover = int(thresholds["recover_streak"])

    # (probe, hop, window) -> metric
    metric_index: dict[tuple[str, int, int], dict[str, Any]] = {}
    for rec in loaded["samples"]:
        metric_index[(rec["probe_id"], rec["hop"], rec["window"])] = window_metric(
            rec["attempts"], thresholds)

    # 心跳缺失窗口集合
    alive_index: dict[tuple[str, int], bool] = {}
    for rec in loaded["heartbeats"]:
        alive_index[(rec["probe_id"], rec["window"])] = bool(rec["alive"])

    health_series: dict[str, dict[int, list[dict[str, Any]]]] = {}
    transitions: list[dict[str, Any]] = []

    for pid, probe in probes.items():
        health_series[pid] = {}
        for hop in probe["path"]:
            state = HEALTHY
            int_streak = deg_streak = healthy_streak = 0
            series: list[dict[str, Any]] = []
            for window in range(n_windows):
                alive = alive_index.get((pid, window), True)
                empty_metric = {"attempts": 0, "success": 0, "fail_count": 0,
                                "loss_rate": 1.0, "rtt_p50_ms": None, "rtt_p90_ms": None,
                                "rtt_mean_ms": None, "rtt_max_ms": None, "window_failed": True}
                if not alive:
                    severity = PROBE_DEAD
                    metric = metric_index.get((pid, hop, window), empty_metric)
                    int_streak = deg_streak = healthy_streak = 0
                else:
                    metric = metric_index.get((pid, hop, window))
                    if metric is None:
                        # 无采样窗口按全失败处理（窗口失败）
                        metric = empty_metric
                    severity = _severity(metric, thresholds)
                    if severity == INTERRUPTED:
                        int_streak += 1
                        deg_streak = healthy_streak = 0
                    elif severity == DEGRADED:
                        deg_streak += 1
                        int_streak = healthy_streak = 0
                    else:
                        healthy_streak += 1
                        int_streak = deg_streak = 0

                next_state = state
                if not alive:
                    next_state = PROBE_DEAD
                elif state == HEALTHY:
                    if int_streak >= enter_int:
                        next_state = INTERRUPTED
                    elif deg_streak >= enter_deg:
                        next_state = DEGRADED
                elif state == DEGRADED:
                    if int_streak >= enter_int:
                        next_state = INTERRUPTED
                    elif healthy_streak >= recover:
                        next_state = HEALTHY
                elif state == INTERRUPTED:
                    if healthy_streak >= recover:
                        next_state = HEALTHY
                    elif deg_streak >= enter_deg:
                        next_state = DEGRADED
                # 探针恢复后从可用重新累计
                if state == PROBE_DEAD and alive:
                    if severity == HEALTHY:
                        next_state = HEALTHY
                    elif severity == DEGRADED:
                        next_state = DEGRADED
                    elif severity == INTERRUPTED:
                        next_state = INTERRUPTED

                point = {
                    "window": window,
                    "logical_time_ms": window * int(cfg["window"]["tick_seconds"]) * 1000,
                    "alive": bool(alive),
                    "state": next_state,
                    "window_severity": severity,
                    "metrics": metric,
                }
                if next_state != state:
                    transitions.append({
                        "probe_id": pid, "hop": hop,
                        "window": window,
                        "logical_time_ms": point["logical_time_ms"],
                        "from_state": state, "to_state": next_state,
                        "evidence": {
                            "fail_count": metric["fail_count"],
                            "loss_rate": metric["loss_rate"],
                            "rtt_p90_ms": metric["rtt_p90_ms"],
                            "rtt_p50_ms": metric["rtt_p50_ms"],
                            "heartbeat_alive": bool(alive),
                            "interrupt_streak": int_streak,
                            "degraded_streak": deg_streak,
                            "healthy_streak": healthy_streak,
                        },
                    })
                    state = next_state
                series.append(point)
            health_series[pid][hop] = series

    return {"health_series": health_series, "transitions": transitions,
            "metric_index": metric_index, "alive_index": alive_index}
