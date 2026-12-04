"""中继掉线/恢复事件的增量重算与全量对账。

增量范围正确性：
  * DOWN(v)：仅 v 失效前所在连通分量可能被拆分，其余分量的成员与内部边不变；
  * UP(v)：v 只会并入其在线邻居所在的若干分量，其余分量不受影响。
因此把受影响范围界定为“事件前受牵连分量的并集 + 事件节点本身”，
范围外节点的割点状态、影响码头与备用路由指纹保持不变，可直接复用上一状态结果。
"""

from .analysis import full_evaluation, evaluate_node_removal
from .graphalg import components_bfs

# 可增量复用字段：仅取决于节点所在分量的局部结构。
# 分量总数、新增分量数、带宽损失等全局量随整张图变化，每轮全量重算，不参与增量复用对账。
INCREMENTAL_FIELDS = (
    "is_cut",
    "affected_nodes",
    "affected_terminals",
    "disconnected_terminals",
    "degraded_terminals",
    "routes",
)


def fingerprint(result):
    return {field: result[field] for field in INCREMENTAL_FIELDS}


def _active_edges(topo, active_nodes):
    return [
        e for e in topo.edges if e.u in active_nodes and e.v in active_nodes
    ]


def affected_scope(topo, event, before_nodes, before_edges):
    """计算事件需要重算的节点范围（基于事件前状态图）。"""
    node_id = event.node_id
    groups = components_bfs(sorted(before_nodes), before_edges)
    scope = set()
    if event.kind == "DOWN":
        for group in groups:
            if node_id in group:
                scope.update(group)
    else:
        # 恢复节点可能仍是离线状态（事件前），其本身不在 before_nodes 中，
        # 需把它此前所在的失联分量（通过其声明链路的对端定位）一并纳入重算范围。
        declared_neighbors = {
            v
            for e in topo.edges
            for v in (e.u, e.v)
            if node_id in (e.u, e.v)
        }
        declared_neighbors.discard(node_id)
        neighbor_ids = {
            v for e in before_edges for v in (e.u, e.v) if node_id in (e.u, e.v)
        }
        neighbor_ids.discard(node_id)
        neighbor_ids |= declared_neighbors
        for group in groups:
            if any(n in neighbor_ids for n in group):
                scope.update(group)
        scope.add(node_id)
    return scope


def _diff_fields(inc_result, full_result):
    diffs = []
    for field in INCREMENTAL_FIELDS:
        if inc_result.get(field) != full_result.get(field):
            diffs.append(field)
    return diffs


def replay_events(topo):
    records = []
    active_nodes = set(topo.nodes)
    active_edges = _active_edges(topo, active_nodes)
    previous_eval = full_evaluation(topo, active_nodes, active_edges)
    previous_map = dict(previous_eval["per_node"])

    for index, event in enumerate(topo.events):
        before_nodes = set(active_nodes)
        before_edges = list(active_edges)
        scope = affected_scope(topo, event, before_nodes, before_edges)

        if event.kind == "DOWN":
            active_nodes.discard(event.node_id)
        else:
            active_nodes.add(event.node_id)
        active_edges = _active_edges(topo, active_nodes)

        full_eval = full_evaluation(topo, active_nodes, active_edges)
        full_map = full_eval["per_node"]

        cut_set = set(full_eval["cut_nodes"])
        # 增量策略：受牵连分量内节点重新执行移除分析；范围外节点只复用局部结构指纹，
        # 全局字段（分量总数/带宽基线）以全量结果为准逐轮刷新。
        incremental_map = {}
        for node_id in active_nodes:
            if node_id in scope:
                incremental_map[node_id] = evaluate_node_removal(
                    topo, node_id, active_nodes, active_edges, cut_set
                )
            else:
                incremental_map[node_id] = {
                    field: previous_map[node_id][field]
                    for field in INCREMENTAL_FIELDS
                }

        reconciliation = _reconcile(
            event.event_id, incremental_map, full_map, active_nodes
        )
        records.append(
            {
                "time": event.time,
                "event_id": event.event_id,
                "node": event.node_id,
                "kind": event.kind,
                "scope_size": len(scope),
                "scope_nodes": sorted(scope),
                "recomputed_nodes": sorted(n for n in scope if n in active_nodes),
                "reused_nodes": sorted(
                    n for n in active_nodes if n not in scope and n in previous_map
                ),
                "cut_nodes_after": full_eval["cut_nodes"],
                "cross_check_mismatches": full_eval["cross_check_mismatches"],
                "reconciliation": reconciliation,
            }
        )
        previous_eval = full_eval
        previous_map = full_map
    return records


def _reconcile(event_id, incremental_map, full_map, active_nodes):
    all_nodes = sorted(set(incremental_map) | set(full_map))
    for node_id in all_nodes:
        inc = incremental_map.get(node_id)
        full = full_map.get(node_id)
        if inc is None or full is None:
            return {
                "consistent": False,
                "event_id": event_id,
                "first_divergent_node": node_id,
                "divergent_fields": ["presence"],
            }
        diff_fields = _diff_fields(inc, full)
        if diff_fields:
            return {
                "consistent": False,
                "event_id": event_id,
                "first_divergent_node": node_id,
                "divergent_fields": diff_fields,
            }
    return {
        "consistent": True,
        "event_id": event_id,
        "message": "增量重算与全量重算逐节点一致，无分歧",
    }
