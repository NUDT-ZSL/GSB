"""沿 仪器—采集网关—汇聚节点—归档端 的确定性队列推演引擎。"""

from __future__ import annotations

from .model import LossReason, Policy, Scenario
from .queueing import QueueNode


def build_routing(scenario: Scenario, policy: Policy, assignment):
    """返回每个时隙每台仪器的路由：(gateway_id, agg_node_id, offline_gap)。"""
    events_by_gateway = {}
    for event in scenario.events:
        events_by_gateway.setdefault(event.gateway_id, []).append(event)

    routing = {}
    for inst in scenario.instruments.values():
        primary = scenario.gateways[inst.gateway_id]
        per_slot = []
        for slot in range(scenario.horizon):
            active = next((event for event in events_by_gateway.get(inst.gateway_id, [])
                           if event.start_slot <= slot <= event.end_slot), None)
            if active is None:
                per_slot.append((primary.gateway_id, primary.agg_node_id, False, None))
                continue
            switch_end = min(active.start_slot + policy.switch_window - 1, active.end_slot)
            target = assignment["assignments"].get(inst.instrument_id)
            if slot <= switch_end or target is None:
                # 切换窗口内漏报，或无备用可承接：报文缺失。
                per_slot.append((None, None, True, active.event_id))
            else:
                backup = scenario.gateways[target]
                per_slot.append((backup.gateway_id, backup.agg_node_id, False, active.event_id))
        routing[inst.instrument_id] = per_slot
    return routing


def simulate(scenario: Scenario, policy: Policy, assignment):
    """执行确定性队列推演，返回完整推演结果（含 drain 时隙）。"""
    routing = build_routing(scenario, policy, assignment)
    horizon = scenario.horizon

    gw_nodes = {
        gid: QueueNode(gid, "GATEWAY", gw.buffer_cap, gw.service_rate)
        for gid, gw in scenario.gateways.items()
    }
    agg_nodes = {
        aid: QueueNode(aid, "AGG", node.buffer_cap, node.service_rate)
        for aid, node in scenario.aggnodes.items()
    }

    node_accounts: dict = {gid: [] for gid in gw_nodes}
    node_accounts.update({aid: [] for aid in agg_nodes})
    losses = []
    inst_stats = {iid: _empty_stats(horizon) for iid in scenario.instruments}
    gw_entry_arrivals = {gid: [0] * horizon for gid in gw_nodes}
    gw_served_by_inst = {gid: {iid: 0 for iid in scenario.instruments} for gid in gw_nodes}
    inst_served_total = {iid: 0 for iid in scenario.instruments}

    def health_of(mapping, node_id, slot):
        series = mapping.get(node_id)
        return series[slot] if series and slot < len(series) else 100

    for slot in range(horizon):
        gw_arrivals: dict = {gid: [] for gid in gw_nodes}
        gap_arrivals: list = []
        # 1) 仪器上报：按仪器标识升序，保证确定性。
        for iid in sorted(scenario.instruments):
            offered = scenario.offered.get(iid, [0] * horizon)[slot]
            inst_stats[iid]["offered"][slot] = offered
            if offered <= 0:
                continue
            gateway_id, _agg_id, is_gap, event_id = routing[iid][slot]
            if is_gap:
                gap_arrivals.append((iid, offered, event_id))
                continue
            gw_arrivals[gateway_id].append((iid, offered))

        for iid, qty, event_id in gap_arrivals:
            losses.append({
                "instrument_id": iid,
                "node_id": scenario.instruments[iid].gateway_id,
                "slot": slot,
                "qty": qty,
                "reason": LossReason.SWITCH_GAP,
                "event_id": event_id,
            })
            inst_stats[iid]["lost"][slot] += qty
            inst_stats[iid]["loss_reasons"][slot].append(LossReason.SWITCH_GAP)

        # 2) 采集网关服务。
        agg_arrivals: dict = {aid: [] for aid in agg_nodes}
        for gid in sorted(gw_nodes):
            arrivals = gw_arrivals[gid]
            gw_entry_arrivals[gid][slot] = sum(qty for _, qty in arrivals)
            account, rejected, served = gw_nodes[gid].step(
                slot, arrivals, health_of(scenario.health_gateway, gid, slot))
            account["rejected_detail"] = list(rejected)
            node_accounts[gid].append(account)
            reason = (LossReason.BACKUP_OVERFLOW
                      if scenario.gateways[gid].is_backup
                      else LossReason.GATEWAY_OVERFLOW)
            for iid, qty in rejected:
                losses.append({"instrument_id": iid, "node_id": gid, "slot": slot,
                               "qty": qty, "reason": reason, "event_id": None})
                inst_stats[iid]["lost"][slot] += qty
                inst_stats[iid]["loss_reasons"][slot].append(reason)
            for iid, qty, enqueue in served:
                inst_stats[iid]["delays"].append(slot - enqueue)
                gw_served_by_inst[gid][iid] += qty
                inst_served_total[iid] += qty
                agg_id = scenario.gateways[gid].agg_node_id
                agg_arrivals[agg_id].append((iid, qty))

        # 3) 汇聚节点服务并归档。
        for aid in sorted(agg_nodes):
            account, rejected, served = agg_nodes[aid].step(
                slot, agg_arrivals[aid], health_of(scenario.health_agg, aid, slot))
            account["rejected_detail"] = list(rejected)
            node_accounts[aid].append(account)
            for iid, qty in rejected:
                losses.append({"instrument_id": iid, "node_id": aid, "slot": slot,
                               "qty": qty, "reason": LossReason.AGG_OVERFLOW,
                               "event_id": None})
                inst_stats[iid]["lost"][slot] += qty
                inst_stats[iid]["loss_reasons"][slot].append(LossReason.AGG_OVERFLOW)
            for iid, qty, enqueue in served:
                inst_stats[iid]["success"][slot] = \
                    inst_stats[iid]["success"].get(slot, 0) + qty
                inst_stats[iid]["archived"][slot] += qty
                inst_stats[iid]["delays"].append(slot - enqueue)

    # 4) drain：无新到达，排空残余积压，保证应到量严格守恒。
    drain_slot = horizon
    while any(node.occupancy > 0 for node in list(gw_nodes.values()) + list(agg_nodes.values())):
        for gid in sorted(gw_nodes):
            account, _rejected, served = gw_nodes[gid].step(drain_slot, [], 100, drain=True)
            account["rejected_detail"] = []
            node_accounts[gid].append(account)
            for iid, qty, enqueue in served:
                agg_id = scenario.gateways[gid].agg_node_id
                agg_arrivals.setdefault(agg_id, []).append((iid, qty))
        for aid in sorted(agg_nodes):
            arrivals = agg_arrivals.get(aid, [])
            account, _rejected, served = agg_nodes[aid].step(
                drain_slot, arrivals, 100, drain=True)
            account["rejected_detail"] = []
            node_accounts[aid].append(account)
            for iid, qty, enqueue in served:
                inst_stats[iid]["success"][drain_slot] = (
                    inst_stats[iid]["success"].get(drain_slot, 0) + qty)
                inst_stats[iid]["delays"].append(drain_slot - enqueue)
                gw_served_by_inst[gid][iid] += qty
                inst_served_total[iid] += qty
        agg_arrivals = {}
        drain_slot += 1

    _finalize_stats(scenario, inst_stats)
    episodes, first_backlog = _backlog_episodes(node_accounts)
    return {
        "routing": routing,
        "node_accounts": node_accounts,
        "losses": losses,
        "instrument_stats": inst_stats,
        "gateway_entry_arrivals": gw_entry_arrivals,
        "gateway_served_by_instrument": gw_served_by_inst,
        "instrument_served_total": inst_served_total,
        "backlog_episodes": episodes,
        "first_backlog": first_backlog,
        "drain_slots": list(range(horizon, drain_slot)),
    }


def _empty_stats(horizon):
    return {
        "offered": [0] * horizon,
        "success": {},
        "archived": [0] * horizon,
        "lost": [0] * horizon,
        "loss_reasons": [[] for _ in range(horizon)],
        "delays": [],
    }


def _finalize_stats(scenario, inst_stats):
    horizon = scenario.horizon
    for iid, stats in inst_stats.items():
        success = [stats["success"].get(slot, 0) for slot in range(horizon)]
        stats["success_series"] = success
        stats["total_offered"] = sum(stats["offered"])
        stats["total_success"] = sum(success) + sum(
            value for slot, value in stats["success"].items() if slot >= horizon)
        stats["total_lost"] = sum(stats["lost"])
        stats["avg_delay"] = (sum(stats["delays"]) // len(stats["delays"])
                              if stats["delays"] else 0)


def _backlog_episodes(node_accounts):
    episodes = []
    firsts = []
    for node_id in sorted(node_accounts):
        open_episode = None
        node_episodes = []
        for acc in node_accounts[node_id]:
            if acc["backlog"] and open_episode is None:
                open_episode = {
                    "node_id": node_id,
                    "node_type": acc["node_type"],
                    "start_slot": acc["slot"],
                    "end_slot": acc["slot"],
                    "peak_occupancy": acc["occupancy"],
                }
            elif acc["backlog"] and open_episode is not None:
                open_episode["end_slot"] = acc["slot"]
                open_episode["peak_occupancy"] = max(open_episode["peak_occupancy"],
                                                      acc["occupancy"])
            elif not acc["backlog"] and open_episode is not None:
                node_episodes.append(open_episode)
                open_episode = None
        if open_episode is not None:
            node_episodes.append(open_episode)
        episodes.extend(node_episodes)
        if node_episodes:
            first = node_episodes[0]
            firsts.append({"node_id": node_id,
                           "node_type": first["node_type"],
                           "slot": first["start_slot"]})
    first_backlog = sorted(firsts, key=lambda item: (item["slot"], item["node_id"]))
    return episodes, first_backlog

