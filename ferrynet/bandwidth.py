"""可用回传带宽与流量需求计算。

可用链路仅统计权重（weight）大于 0 的边；权重为 0 的链路保留连通性，
但不参与可用带宽计算。
"""

import heapq

from . import ROLE_SHORE, ROLE_TERMINAL, DEVICE_ROLES


def usable_edges(edges):
    return [e for e in edges if e.weight > 0]


def widest_bandwidth_to_shore(adj, shore_ids):
    """多源最大瓶颈路径：每个节点到任一岸基服务的可用带宽。

    以全部岸基服务为源（初始带宽 +inf），用最大堆按 Dijkstra 方式松弛，
    bottleneck(node) = max over paths min(edge.bandwidth on path)。
    不可达返回 0.0。
    """
    inf = float("inf")
    best = {nid: 0.0 for nid in adj}
    heap = []
    for shore in shore_ids:
        if shore in best:
            best[shore] = inf
            heapq.heappush(heap, (-inf, shore))
    while heap:
        neg_bw, cur = heapq.heappop(heap)
        cur_bw = -neg_bw
        if cur_bw != best[cur]:
            continue
        for nxt, edge in adj[cur]:
            if edge.weight <= 0:
                continue
            candidate = min(cur_bw, edge.bandwidth)
            if candidate > best[nxt]:
                best[nxt] = candidate
                heapq.heappush(heap, (-candidate, nxt))
    return best


def traffic_demand(topo):
    """按码头汇总其下属闸机/船载终端在全部逻辑时刻的回传流量需求（Mbps）。"""
    parent = _terminal_parent(topo)
    demand = {}
    for flow in topo.flows:
        terminal_id = parent.get(flow.node_id)
        if terminal_id is None:
            continue
        demand[terminal_id] = demand.get(terminal_id, 0.0) + flow.mbps
    return {k: round(v, 2) for k, v in sorted(demand.items())}


def _terminal_parent(topo):
    parent = {}
    for edge in topo.edges:
        roles = (topo.nodes[edge.u].role, topo.nodes[edge.v].role)
        if ROLE_TERMINAL in roles and any(r in DEVICE_ROLES for r in roles):
            terminal_id = edge.u if topo.nodes[edge.u].role == ROLE_TERMINAL else edge.v
            device_id = edge.v if terminal_id == edge.u else edge.u
            parent[device_id] = terminal_id
    return parent


def reachable_shores(adj, terminal_id, shore_ids):
    """返回码头在当前图上可连通的岸基服务集合（不计权重，仅看连通性）。"""
    seen = {terminal_id}
    queue = [terminal_id]
    head = 0
    while head < len(queue):
        cur = queue[head]
        head += 1
        for nxt, _edge in adj[cur]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return sorted(s for s in shore_ids if s in seen)


def terminal_bandwidth_table(topo, active_nodes=None, active_edges=None):
    """返回每个码头的基线/当前可用回传带宽、可达岸基与流量需求。"""
    adj = topo.adjacency(active_nodes, active_edges)
    shore_ids = [
        nid for nid in adj if topo.nodes[nid].role == ROLE_SHORE
    ]
    widest = widest_bandwidth_to_shore(adj, shore_ids)
    demand = traffic_demand(topo)
    table = {}
    for terminal_id in sorted(n for n in adj if topo.nodes[n].role == ROLE_TERMINAL):
        table[terminal_id] = {
            "terminal": terminal_id,
            "reachable_shores": reachable_shores(adj, terminal_id, shore_ids),
            "bandwidth_mbps": round(widest.get(terminal_id, 0.0), 2),
            "demand_mbps": round(demand.get(terminal_id, 0.0), 2),
        }
    return table


def bandwidth_loss(baseline_table, after_table):
    """逐码头计算带宽损失与影响排序。"""
    rows = []
    for terminal_id, base in baseline_table.items():
        after = after_table.get(
            terminal_id,
            {"reachable_shores": [], "bandwidth_mbps": 0.0, "demand_mbps": base["demand_mbps"]},
        )
        base_bw = base["bandwidth_mbps"]
        after_bw = after["bandwidth_mbps"]
        loss = round(base_bw - after_bw, 2)
        ratio = round(loss / base_bw, 4) if base_bw > 0 else 0.0
        rows.append(
            {
                "terminal": terminal_id,
                "base_mbps": base_bw,
                "after_mbps": after_bw,
                "loss_mbps": loss,
                "loss_ratio": ratio,
                "demand_mbps": base["demand_mbps"],
                "still_connected": bool(after["reachable_shores"]),
                "reachable_shores_after": after["reachable_shores"],
            }
        )
    rows.sort(key=lambda r: (-r["loss_mbps"], -r["demand_mbps"], r["terminal"]))
    return rows
