"""动作建议：分流 / 降级 / 维持原链路的收益与代价评估及排序。

排序规则：先按达标提升降序，提升相同按资源代价升序，再按动作名稳定次序。
"""

from .attribution import worst_degraded_segment
from .health import overlap_seconds
from .simulate import simulate, simulated_rate

ACTION_LABELS = {
    "keep": "维持原链路",
    "divert": "备用通道分流",
    "degrade": "图传非实时降级",
}


def _degraded_interval_count(health_report):
    return sum(
        len(link["degraded_intervals"]) for link in health_report["links"].values()
    )


def _degrade_affected(flows, health_report):
    """图传降级影响的警情数：图传段区间与图传通道劣化区间有重叠。"""
    intervals = health_report["links"]["video_channel"]["degraded_intervals"]
    count = 0
    for flow in flows:
        t0 = flow["times"]["t_station_recv"]
        t1 = flow["times"]["t_feedback_est"]
        if any(
            overlap_seconds(t0, t1, iv["start"], iv["end"]) > 0 for iv in intervals
        ):
            count += 1
    return count


def build_recommendations(valid_flows, topology, health, policy, health_report,
                          overtime_count):
    flows = list(valid_flows.values())
    trigger = policy["trigger"]
    degraded_count = _degraded_interval_count(health_report)
    worst = worst_degraded_segment(topology, health_report)
    divert_seg = worst["segment"] if worst else None

    sims = {}
    rates = {}
    for action in ("keep", "divert", "degrade"):
        sim = simulate(flows, topology, health, policy, action=action,
                       divert_seg=divert_seg)
        sims[action] = sim
        rates[action] = simulated_rate(sim, valid_flows, policy["time_limits"])

    base_rate = rates["keep"]["on_time_rate"] or 0.0
    divert_cost_channels = -(-sims["divert"]["diverted_count"] // 10)  # 每通道承载10起
    degrade_affected = _degrade_affected(flows, health_report)

    actions = [
        {
            "action": "keep",
            "label": ACTION_LABELS["keep"],
            "expected_on_time_rate": rates["keep"]["on_time_rate"],
            "gain": 0.0,
            "cost": 0,
            "cost_detail": {"backup_channels": 0, "affected_incidents": 0},
            "trigger": {"condition": "始终可选", "triggered": True},
        },
        {
            "action": "divert",
            "label": ACTION_LABELS["divert"],
            "target_segment": divert_seg,
            "expected_on_time_rate": rates["divert"]["on_time_rate"],
            "gain": round((rates["divert"]["on_time_rate"] or 0.0) - base_rate, 6),
            "cost": divert_cost_channels,
            "cost_detail": {
                "backup_channels": divert_cost_channels,
                "affected_incidents": sims["divert"]["diverted_count"],
            },
            "trigger": {
                "condition": "劣化区间数(%d) >= 阈值(%d) 或 超标警情数(%d) >= 阈值(%d)"
                % (
                    degraded_count,
                    trigger["degraded_intervals"],
                    overtime_count,
                    trigger["overtime_incidents"],
                ),
                "triggered": degraded_count >= trigger["degraded_intervals"]
                or overtime_count >= trigger["overtime_incidents"],
            },
        },
        {
            "action": "degrade",
            "label": ACTION_LABELS["degrade"],
            "target_segment": "feedback",
            "expected_on_time_rate": rates["degrade"]["on_time_rate"],
            "gain": round((rates["degrade"]["on_time_rate"] or 0.0) - base_rate, 6),
            "cost": degrade_affected,
            "cost_detail": {
                "backup_channels": 0,
                "affected_incidents": degrade_affected,
            },
            "trigger": {
                "condition": "图传通道存在劣化区间 或 超标警情数(%d) >= 阈值(%d)"
                % (overtime_count, trigger["overtime_incidents"]),
                "triggered": bool(
                    health_report["links"]["video_channel"]["degraded_intervals"]
                )
                or overtime_count >= trigger["overtime_incidents"],
            },
        },
    ]
    order = {"keep": 0, "divert": 1, "degrade": 2}
    actions.sort(key=lambda a: (-a["gain"], a["cost"], order[a["action"]]))
    for rank, action in enumerate(actions, start=1):
        action["rank"] = rank
    return {
        "baseline_simulated_rate": rates["keep"],
        "divert_target_segment": divert_seg,
        "recommendations": actions,
        "simulations": sims,
    }
