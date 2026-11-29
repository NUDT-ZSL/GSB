"""链路劣化区间识别与积压起点唯一归因。"""

from __future__ import annotations

from .model import Policy


SURGE = "INSTRUMENT_SURGE"
DECLINE = "GATEWAY_CAPACITY_DECLINE"
BACKPRESSURE = "DOWNSTREAM_BACKPRESSURE"
DEGRADATION = "LINK_DEGRADATION"
CAPACITY_LIMIT = "CAPACITY_LIMIT"


def _sliding_avg(values, slot, window):
    start = max(0, slot - window + 1)
    segment = values[start:slot + 1]
    return sum(segment) // len(segment) if segment else 0


def _baseline_avg(values, slot, window):
    start = max(0, slot - window)
    segment = values[start:slot]
    return sum(segment) // len(segment) if segment else 0


def _is_surge(series, start, policy):
    if start < 2:
        return False
    current = _sliding_avg(series, start, policy.health_window)
    baseline = _baseline_avg(series, start, policy.baseline_window)
    if baseline == 0:
        return False
    return current >= int(baseline * policy.surge_ratio) + 1


def _is_decline(health_series, start, policy):
    if start < policy.health_window:
        return False
    window = health_series[max(0, start - policy.health_window + 1):start + 1]
    if len(window) < policy.health_window:
        return False
    return sum(window) / len(window) < policy.health_floor


def detect_degradation(scenario, policy: Policy):
    """依据健康分滑动窗口识别劣化区间（连续低于阈值的时隙段）。"""
    intervals = []
    for mapping, node_type in ((scenario.health_gateway, "GATEWAY"),
                               (scenario.health_agg, "AGG")):
        for node_id in sorted(mapping):
            series = mapping[node_id]
            start = None
            for slot, health in enumerate(series):
                window = series[max(0, slot - policy.health_window + 1):slot + 1]
                degraded = len(window) == policy.health_window and \
                    sum(window) / len(window) < policy.health_floor
                if degraded and start is None:
                    start = slot
                elif not degraded and start is not None:
                    intervals.append({"node_id": node_id, "node_type": node_type,
                                      "start_slot": start, "end_slot": slot - 1,
                                      "label": DEGRADATION})
                    start = None
            if start is not None:
                intervals.append({"node_id": node_id, "node_type": node_type,
                                  "start_slot": start, "end_slot": len(series) - 1,
                                  "label": DEGRADATION})
    return intervals


def attribute_backlogs(scenario, policy: Policy, sim_result):
    """对每个积压起点给出唯一归因节点与候选成因标签。"""
    accounts = sim_result["node_accounts"]
    horizon = scenario.horizon
    arrivals_gateway = sim_result["gateway_entry_arrivals"]
    attr_rows = []

    for episode in sim_result["backlog_episodes"]:
        node_id = episode["node_id"]
        start = episode["start_slot"]
        if start >= horizon:
            continue
        candidates = []

        if episode["node_type"] == "GATEWAY":
            # 下游汇聚节点回压：上游网关积压起点处，汇聚节点已处于积压。
            agg_id = scenario.gateways[node_id].agg_node_id
            agg_at = _account_at(accounts.get(agg_id, []), start)
            if agg_at is not None and agg_at["backlog"]:
                candidates.append(BACKPRESSURE)

            # 网关处理能力下降：健康分滑窗均值低于阈值。
            health_series = scenario.health_gateway.get(node_id, [100] * horizon)
            if _is_decline(health_series, start, policy):
                candidates.append(DECLINE)

            # 仪器上报量突增：到达量高于历史基线的 surge_ratio 倍。
            if _is_surge(arrivals_gateway[node_id], start, policy):
                candidates.append(SURGE)
        else:
            # 汇聚节点回压视角：自身处理能力下降或入口突增。
            health_series = scenario.health_agg.get(node_id, [100] * horizon)
            if _is_decline(health_series, start, policy):
                candidates.append(DECLINE)
            agg_series = [acc["arrival"] for acc in accounts[node_id]
                          if not acc["drain"]]
            if _is_surge(agg_series, start, policy):
                candidates.append(SURGE)
            # 汇聚节点下游为归档端，归档端无限服务，故无第三类回压。

        if BACKPRESSURE in candidates:
            label = BACKPRESSURE
        elif DECLINE in candidates:
            label = DECLINE
        elif SURGE in candidates:
            label = SURGE
        else:
            label = CAPACITY_LIMIT
        attr_rows.append({
            "node_id": node_id,
            "node_type": episode["node_type"],
            "backlog_start_slot": start,
            "backlog_end_slot": episode["end_slot"],
            "attribution_node_id": _attribution_node(scenario, episode["node_type"],
                                                      node_id, label),
            "candidate_labels": candidates or [CAPACITY_LIMIT],
            "label": label,
        })
    attr_rows.sort(key=lambda row: (row["backlog_start_slot"], row["node_id"]))
    return attr_rows


def _account_at(accounts, slot):
    for acc in accounts:
        if acc["slot"] == slot:
            return acc
    return None


def _attribution_node(scenario, node_type, node_id, label):
    if label == BACKPRESSURE and node_type == "GATEWAY":
        return scenario.gateways[node_id].agg_node_id
    return node_id

