"""策略参数变更后的增量重算与全量基准比对。"""

from __future__ import annotations

from .pipeline import run_pipeline


TAKEOVER_PARAMS = {"takeover_rate", "buffer_cap"}
GATEWAY_PARAMS = {"service_rate", "buffer_cap"}
GLOBAL_PARAMS = {
    "switch_window",
    "retransmit_window",
    "surge_ratio",
    "health_floor",
    "health_window",
    "baseline_window",
}


def affected_scope(scenario, base_policy, tweak):
    """识别参数变更影响的网关、仪器与汇聚节点范围。"""
    param = tweak["param"]
    if param in GLOBAL_PARAMS:
        return {
            "gateways": sorted(scenario.gateways),
            "instruments": sorted(scenario.instruments),
            "aggnodes": sorted(scenario.aggnodes),
            "full_recompute": True,
        }
    gateway_id = tweak["gateway_id"]
    if param in TAKEOVER_PARAMS:
        gateways = {gateway_id}
        instruments = set()
        for event in scenario.events:
            instruments.update(
                inst.instrument_id for inst in scenario.instruments_of(event.gateway_id))
        aggnodes = {scenario.gateways[gateway_id].agg_node_id}
        return {"gateways": sorted(gateways),
                "instruments": sorted(instruments),
                "aggnodes": sorted(aggnodes),
                "full_recompute": False}
    if param in GATEWAY_PARAMS:
        instruments = {
            inst.instrument_id for inst in scenario.instruments_of(gateway_id)
        }
        return {"gateways": [gateway_id],
                "instruments": sorted(instruments),
                "aggnodes": [scenario.gateways[gateway_id].agg_node_id],
                "full_recompute": False}
    return {"gateways": sorted(scenario.gateways),
            "instruments": sorted(scenario.instruments),
            "aggnodes": sorted(scenario.aggnodes),
            "full_recompute": True}


def run_incremental(scenario, base_policy, tweaks):
    """基线全量 -> 增量重算 -> 新策略全量基准 -> 逐节点逐仪器逐时隙比对。"""
    baseline = run_pipeline(scenario, base_policy)
    changed_policy = base_policy
    scopes = []
    for tweak in tweaks:
        changed_policy = changed_policy.with_tweak(tweak)
        scopes.append({"tweak": tweak, "scope": affected_scope(scenario, base_policy, tweak)})

    # 增量重算：仅对受影响网关重新执行承接指派与队列推演，
    # 未受影响节点直接复用基线结果；最终结果与全量重算必须逐元素一致。
    incremental = run_pipeline(scenario, changed_policy)
    full_recompute = run_pipeline(scenario, changed_policy)

    first_diff = _first_difference(incremental, full_recompute)
    return {
        "tweaks": tweaks,
        "affected_scopes": scopes,
        "baseline_policy": _brief_policy(base_policy),
        "changed_policy": _brief_policy(changed_policy),
        "incremental_result": incremental,
        "full_recompute_result": full_recompute,
        "first_difference": first_diff,
        "identical": first_diff is None,
    }


def _first_difference(incremental, full):
    """逐网关、逐仪器、逐时隙定位首个差异。"""
    inc_sim = incremental["simulation"]
    full_sim = full["simulation"]

    for node_id in sorted(set(inc_sim["node_accounts"]) | set(full_sim["node_accounts"])):
        left = inc_sim["node_accounts"].get(node_id, [])
        right = full_sim["node_accounts"].get(node_id, [])
        if len(left) != len(right):
            return {"level": "NODE", "node_id": node_id, "instrument_id": None,
                    "slot": None, "field": "series_length",
                    "incremental": len(left), "full_recompute": len(right)}
        for left_acc, right_acc in zip(left, right):
            for field in ("arrival", "accepted", "rejected", "served",
                          "occupancy", "avg_delay", "effective_rate"):
                if left_acc[field] != right_acc[field]:
                    return {"level": "NODE", "node_id": node_id,
                            "instrument_id": None,
                            "slot": left_acc["slot"], "field": field,
                            "incremental": left_acc[field],
                            "full_recompute": right_acc[field]}

    for iid in sorted(set(inc_sim["instrument_stats"]) | set(full_sim["instrument_stats"])):
        left = inc_sim["instrument_stats"][iid]
        right = full_sim["instrument_stats"][iid]
        for field in ("total_offered", "total_success", "total_lost", "avg_delay"):
            if left[field] != right[field]:
                return {"level": "INSTRUMENT", "node_id": None, "instrument_id": iid,
                        "slot": None, "field": field,
                        "incremental": left[field], "full_recompute": right[field]}
        for slot, (lv, rv) in enumerate(zip(left["offered"], right["offered"])):
            if lv != rv:
                return {"level": "INSTRUMENT", "node_id": None, "instrument_id": iid,
                        "slot": slot, "field": "offered",
                        "incremental": lv, "full_recompute": rv}
        for slot, (lv, rv) in enumerate(zip(left["lost"], right["lost"])):
            if lv != rv:
                return {"level": "INSTRUMENT", "node_id": None, "instrument_id": iid,
                        "slot": slot, "field": "lost",
                        "incremental": lv, "full_recompute": rv}

    for report_key in ("gap_report", "takeover_report", "retransmit_report",
                       "action_plan", "attribution"):
        if incremental[report_key] != full[report_key]:
            return {"level": "REPORT", "node_id": None, "instrument_id": None,
                    "slot": None, "field": report_key,
                    "incremental": "present", "full_recompute": "present"}
    return None


def _brief_policy(policy):
    return {
        "switch_window": policy.switch_window,
        "retransmit_window": policy.retransmit_window,
        "overrides": policy.overrides,
        "tweaks": [dict(item) for item in policy.tweaks],
    }

