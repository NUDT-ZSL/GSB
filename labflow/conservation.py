"""应到量守恒与入口到达量守恒校验。"""

from __future__ import annotations


def check_conservation(scenario, sim_result):
    stats = sim_result["instrument_stats"]
    served_map = sim_result["gateway_served_by_instrument"]
    checks = []

    # 1) 仪器级：应到量 = 成功量 + 缺口量。
    for iid in sorted(scenario.instruments):
        item = stats[iid]
        checks.append({
            "scope": "INSTRUMENT",
            "object_id": iid,
            "offered": item["total_offered"],
            "served": item["total_success"],
            "gap": item["total_lost"],
            "balanced": item["total_offered"] == item["total_success"] + item["total_lost"],
        })

    # 2) 网关级：下辖仪器应到量 = 本辖仪器总成功量（含改接后由备用网关服务）+ 缺口量。
    for gid in sorted(scenario.gateways):
        members = [inst.instrument_id for inst in scenario.instruments_of(gid)]
        offered = sum(stats[iid]["total_offered"] for iid in members)
        missing = sum(stats[iid]["total_lost"] for iid in members)
        served = sum(stats[iid]["total_success"] for iid in members)
        checks.append({
            "scope": "GATEWAY",
            "object_id": gid,
            "offered": offered,
            "served": served,
            "gap": missing,
            "balanced": offered == served + missing,
        })

    # 2b) 物理网关级：入口到达量 = 服务量 + 拒绝量（缓冲最终排空）。
    for gid in sorted(scenario.gateways):
        accounts = sim_result["node_accounts"][gid]
        arrival = sum(acc["arrival"] for acc in accounts)
        served = sum(acc["served"] for acc in accounts)
        rejected = sum(acc["rejected"] for acc in accounts)
        checks.append({
            "scope": "GATEWAY_ENTRY",
            "object_id": gid,
            "arrival": arrival,
            "served": served,
            "rejected": rejected,
            "balanced": arrival == served + rejected,
        })

    # 3) 节点入口（逐时隙）：入口到达量 = 服务量 + 拒绝量 + 本时隙占用增量。
    for node_id in sorted(sim_result["node_accounts"]):
        accounts = sim_result["node_accounts"][node_id]
        previous_occupancy = 0
        for acc in accounts:
            if acc["drain"]:
                continue
            delta = acc["occupancy"] - previous_occupancy
            balanced = acc["arrival"] == acc["served"] + acc["rejected"] + delta
            checks.append({
                "scope": "NODE_ENTRY",
                "object_id": node_id,
                "slot": acc["slot"],
                "arrival": acc["arrival"],
                "served": acc["served"],
                "rejected": acc["rejected"],
                "occupancy_delta": delta,
                "balanced": balanced,
            })
            previous_occupancy = acc["occupancy"]

    return {
        "checks": checks,
        "all_balanced": all(row["balanced"] for row in checks),
        "failure_count": sum(1 for row in checks if not row["balanced"]),
    }

