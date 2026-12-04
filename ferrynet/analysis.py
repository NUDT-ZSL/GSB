"""割点判定、移除影响分析与全量评估流水线。"""

from .graphalg import (
    canonical_partition,
    components_bfs,
    components_dsu,
    cross_check_components,
    remove_node,
)
from .bandwidth import (
    bandwidth_loss,
    terminal_bandwidth_table,
    usable_edges,
)
from .routes import rank_routes, shore_ids_of
from . import ROLE_TERMINAL


def state_after_events(topo, upto_index=None):
    """根据事件前缀返回当前在线节点与生效链路。"""
    active_nodes = set(topo.nodes)
    for event in topo.events[:upto_index]:
        if event.kind == "DOWN":
            active_nodes.discard(event.node_id)
        else:
            active_nodes.add(event.node_id)
    active_edges = [
        e for e in topo.edges if e.u in active_nodes and e.v in active_nodes
    ]
    return active_nodes, active_edges


def evaluate_node_removal(topo, removed_id, active_nodes, active_edges, cut_set):
    """分析单个节点移除后的分量、码头影响、带宽损失与备用路由。"""
    nodes_sorted = sorted(active_nodes)
    groups_dsu, groups_bfs, mismatch = cross_check_components(
        removed_id, nodes_sorted, active_edges
    )
    baseline_table = terminal_bandwidth_table(topo, active_nodes, active_edges)

    rem_nodes, rem_edges = remove_node(removed_id, nodes_sorted, active_edges)
    pre_groups = components_bfs(nodes_sorted, active_edges)
    pre_neighbors = {
        n
        for group in pre_groups
        if removed_id in group
        for n in group
        if n != removed_id
    }
    after_table = terminal_bandwidth_table(topo, rem_nodes, rem_edges)
    loss_rows = bandwidth_loss(baseline_table, after_table)

    shore_ids = [s for s in shore_ids_of(topo, rem_nodes)]
    usable_adj = topo.adjacency(rem_nodes, usable_edges(rem_edges))

    # 局部结构定义：移除前与被移除节点同属一个连通分量的节点，在移除后落入的
    # 各分量成员并集即为受影响节点。该集合只取决于局部分量，不受远端事件影响，
    # 因此可被增量重算安全复用；岸基可达性由 disconnected_terminals 单独刻画。
    affected_set = set()
    for group in groups_bfs:
        if any(member in pre_neighbors for member in group):
            affected_set.update(group)

    component_terminals = sorted(
        nid for nid in affected_set if topo.nodes[nid].role == ROLE_TERMINAL
    )
    # 局部定义：移除后落入“不含岸基服务”分量的码头即失去回传路径。
    # 该判断只依赖被移除节点所在分量的局部成员构成，可被增量安全复用。
    shore_member_set = {
        n
        for group in groups_bfs
        if any(topo.nodes[m].role == "SHORE_SERVICE" for m in group)
        for n in group
    }
    disconnected = sorted(
        nid
        for nid in component_terminals
        if nid not in shore_member_set
    )
    # 受影响码头 = 真正发生回传损失的码头：失去岸基路径，或仍连通但可用带宽下降。
    # 非割点（移除后无分裂、无损失）不会出现在该列表中。
    degraded = [
        row["terminal"]
        for row in loss_rows
        if row["terminal"] in component_terminals
        and row["terminal"] not in disconnected
        and row["loss_mbps"] > 0
    ]
    affected_terminals = sorted(set(disconnected) | set(degraded))

    routes = {}
    for terminal_id in affected_terminals:
        if terminal_id in disconnected:
            routes[terminal_id] = []
        else:
            routes[terminal_id] = rank_routes(
                topo, usable_adj, terminal_id, shore_ids, cut_set, removed_id
            )

    broken_edges = sorted(
        (e.edge_id for e in active_edges if removed_id in (e.u, e.v))
    )
    components = canonical_partition(groups_bfs)
    component_views = []
    for group in components:
        component_views.append(
            {
                "members": list(group),
                "terminals": sorted(
                    n for n in group if topo.nodes[n].role == ROLE_TERMINAL
                ),
                "shore_services": sorted(
                    n for n in group if topo.nodes[n].role == "SHORE_SERVICE"
                ),
            }
        )

    base_components = len(components_bfs(nodes_sorted, active_edges))
    added_components = max(0, len(groups_bfs) - base_components)

    return {
        "node": removed_id,
        "is_cut": added_components > 0,
        "component_count_before": base_components,
        "component_count_after": len(groups_bfs),
        "added_components": added_components,
        "affected_nodes": sorted(affected_set),
        "affected_terminals": affected_terminals,
        "disconnected_terminals": disconnected,
        "degraded_terminals": degraded,
        "broken_edges": broken_edges,
        "components": component_views,
        "cross_check": {
            "dsu_partition": groups_dsu,
            "bfs_partition": groups_bfs,
            "mismatch": mismatch,
        },
        "bandwidth_impact": loss_rows,
        "routes": routes,
    }


def full_evaluation(topo, active_nodes=None, active_edges=None):
    """对当前状态图做全量割点评估，返回逐节点结果与交叉比对结论。"""
    if active_nodes is None:
        active_nodes, active_edges = state_after_events(topo)
    nodes_sorted = sorted(active_nodes)

    cross_mismatches = []
    cut_set = set()
    for node_id in nodes_sorted:
        groups_dsu, groups_bfs, mismatch = cross_check_components(
            node_id, nodes_sorted, active_edges
        )
        if mismatch is not None:
            cross_mismatches.append(
                {"node": node_id, **mismatch}
            )
        base_count = len(components_bfs(nodes_sorted, active_edges))
        if len(groups_bfs) - base_count > 0:
            cut_set.add(node_id)

    per_node = {}
    for node_id in nodes_sorted:
        per_node[node_id] = evaluate_node_removal(
            topo, node_id, active_nodes, active_edges, cut_set
        )
    return {
        "active_nodes": nodes_sorted,
        "active_edges": sorted(e.edge_id for e in active_edges),
        "cut_nodes": sorted(cut_set),
        "cross_check_mismatches": cross_mismatches,
        "per_node": per_node,
    }


def verify_truth(topo, evaluation):
    """用种子内嵌真值核对割点判定与移除后分量数，并由独立并查集复算。"""
    checks = []
    ok = True
    per_node = evaluation["per_node"]
    nodes_sorted = evaluation["active_nodes"]
    active_edges = [
        e
        for e in topo.edges
        if e.u in set(nodes_sorted) and e.v in set(nodes_sorted)
    ]
    for node_id in sorted(topo.truth):
        record = topo.truth[node_id]
        actual = per_node.get(node_id)
        if actual is None:
            checks.append(
                {
                    "node": node_id,
                    "status": "OFFLINE",
                    "expected_cut": record.is_cut,
                    "expected_components": record.components_after_removal,
                    "actual_cut": None,
                    "actual_components": None,
                }
            )
            continue
        rem_nodes, rem_edges = remove_node(node_id, nodes_sorted, active_edges)
        dsu_groups = components_dsu(rem_nodes, rem_edges)
        dsu_count = len(dsu_groups)
        cut_match = actual["is_cut"] == record.is_cut
        comp_match = dsu_count == record.components_after_removal
        if not (cut_match and comp_match):
            ok = False
        checks.append(
            {
                "node": node_id,
                "status": "PASS" if cut_match and comp_match else "FAIL",
                "expected_cut": record.is_cut,
                "actual_cut": actual["is_cut"],
                "expected_components": record.components_after_removal,
                "dsu_components": dsu_count,
                "cut_match": cut_match,
                "component_match": comp_match,
            }
        )
    return {"all_pass": ok, "checks": checks}
