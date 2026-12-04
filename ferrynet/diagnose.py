"""指定节点的移除影响诊断视图。"""

import hashlib

from .analysis import full_evaluation, state_after_events
from .bandwidth import usable_edges
from .events import replay_events
from .routes import rank_routes, shore_ids_of
from . import ROLE_LABELS


def data_version(topo, event_prefix=None):
    """以声明内容与已应用事件前缀生成可回溯的数据来源版本。"""
    digest = hashlib.sha256()
    if topo.source_path:
        digest.update(topo.source_path.encode("utf-8"))
    digest.update(f"seed={topo.seed};v={topo.decl_version}".encode("utf-8"))
    applied = topo.events[:event_prefix]
    for event in applied:
        digest.update(
            f"|{event.time}:{event.event_id}:{event.node_id}:{event.kind}".encode()
        )
    return digest.hexdigest()[:16]


def build_view(topo, node_id, event_prefix=None):
    if node_id not in topo.nodes:
        raise KeyError(f"节点不存在：{node_id}")
    active_nodes, active_edges = state_after_events(topo, event_prefix)
    evaluation = full_evaluation(topo, active_nodes, active_edges)
    if node_id not in active_nodes:
        raise ValueError(
            f"节点 {node_id} 在事件前缀 {event_prefix} 后处于离线状态，无法移除"
        )
    result = evaluation["per_node"][node_id]

    rem_nodes = [n for n in active_nodes if n != node_id]
    rem_edges = [e for e in active_edges if node_id not in (e.u, e.v)]
    usable_adj = topo.adjacency(rem_nodes, usable_edges(rem_edges))
    shore_ids = shore_ids_of(topo, rem_nodes)

    component_views = []
    for comp in result["components"]:
        role_map = {
            n: ROLE_LABELS[topo.nodes[n].role] for n in comp["members"]
        }
        component_views.append(
            {
                "members": comp["members"],
                "member_roles": role_map,
                "terminals": comp["terminals"],
                "shore_services": comp["shore_services"],
                "has_shore": bool(comp["shore_services"]),
            }
        )

    broken = [
        {
            "edge_id": e.edge_id,
            "endpoints": [e.u, e.v],
            "bandwidth_mbps": e.bandwidth,
            "weight": e.weight,
            "redundant": e.redundant,
        }
        for e in active_edges
        if node_id in (e.u, e.v)
    ]

    backup_paths = {}
    for terminal_id in result["affected_terminals"]:
        if terminal_id in result["disconnected_terminals"]:
            backup_paths[terminal_id] = {
                "status": "NO_PATH",
                "routes": [],
            }
        else:
            backup_paths[terminal_id] = {
                "status": "AVAILABLE",
                "routes": rank_routes(
                    topo,
                    usable_adj,
                    terminal_id,
                    shore_ids,
                    set(evaluation["cut_nodes"]),
                    node_id,
                ),
            }

    applied_events = [
        e.event_id for e in topo.events[:event_prefix]
    ]
    return {
        "node": node_id,
        "node_role": topo.nodes[node_id].role,
        "is_cut": result["is_cut"],
        "data_version": data_version(topo, event_prefix),
        "declaration_version": topo.decl_version,
        "seed": topo.seed,
        "applied_events": applied_events,
        "active_node_count": len(active_nodes),
        "components_before": result["component_count_before"],
        "components_after": result["component_count_after"],
        "added_components": result["added_components"],
        "components": component_views,
        "broken_edges": broken,
        "affected_terminals": result["affected_terminals"],
        "disconnected_terminals": result["disconnected_terminals"],
        "bandwidth_impact": result["bandwidth_impact"],
        "backup_paths": backup_paths,
        "cross_check_mismatch": result["cross_check"]["mismatch"],
    }


def latest_event_prefix(topo):
    return len(topo.events)


def event_replay_summary(topo):
    return replay_events(topo)
