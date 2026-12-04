"""订阅依赖拓扑 → 传播图、可达性、直接/间接影响与传播路径。"""

from __future__ import annotations

from collections import deque
from typing import Any

from .validate import topology_indexes


def node_type(node_id: str) -> str:
    if node_id.startswith("LT-"):
        return "terminal"
    if node_id.startswith("CH-"):
        return "channel"
    if node_id.startswith("EX-"):
        return "exhibit"
    return "unknown"


def build_edges(data: dict[str, Any]) -> list[dict[str, str]]:
    """构建有向传播边（配置下发方向）。

    channel_relay : 上游通道 → 下游通道（下游通道继承/派生）
    subscription  : 通道 → 订阅终端
    terminal_relay: 上游中继终端 → 下游终端
    exhibit_dep   : 终端 → 展项（终端-通道组合为展项供光）
    """
    edges: list[dict[str, str]] = []
    for edge in data["topology"].get("channel_dependencies", []):
        edges.append({
            "src": edge["from_channel"], "dst": edge["to_channel"],
            "type": "channel_relay",
            "relation": edge.get("relation", "downstream_relay"),
        })
    for edge in data["subscriptions"]["edges"]:
        edges.append({
            "src": edge["channel_id"], "dst": edge["terminal_id"],
            "type": "subscription", "relation": "subscribe",
        })
    for link in data["topology"].get("terminal_links", []):
        edges.append({
            "src": link["from_terminal"], "dst": link["to_terminal"],
            "type": "terminal_relay",
            "relation": link.get("relation", "gateway_relay"),
        })
    for dep in data["topology"]["exhibit_dependencies"]:
        edges.append({
            "src": dep["terminal_id"], "dst": dep["exhibit_id"],
            "type": "exhibit_dep",
            "relation": "provide_illuminance",
            "channel_id": dep["channel_id"],
        })
    return edges


def build_adjacency(edges: list[dict[str, str]]) -> dict[str, list[dict[str, str]]]:
    adj: dict[str, list[dict[str, str]]] = {}
    for edge in edges:
        adj.setdefault(edge["src"], []).append(edge)
    for neighbors in adj.values():
        neighbors.sort(key=lambda e: (e["dst"], e["type"]))
    return adj


def bfs_reachable(seeds: list[str], adj: dict[str, list[dict[str, str]]], include_exhibits: bool = False) -> set[str]:
    seen: set[str] = set()
    queue: deque[str] = deque()
    for seed in seeds:
        if seed not in seen:
            seen.add(seed)
            queue.append(seed)
    while queue:
        node = queue.popleft()
        for edge in adj.get(node, []):
            if edge["type"] == "exhibit_dep" and not include_exhibits:
                continue
            nxt = edge["dst"]
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def shortest_path(
    seeds: list[str], target: str, adj: dict[str, list[dict[str, str]]], *, include_exhibits: bool = True
) -> dict[str, Any] | None:
    """多源 BFS 求 seed→target 的一条最短路径，返回节点与边类型序列。"""
    if target in seeds:
        return {"nodes": [target], "edge_types": [], "seed": target}
    prev: dict[str, tuple[str, dict[str, str]]] = {}
    visited: set[str] = set(seeds)
    queue: deque[str] = deque(seeds)
    while queue:
        node = queue.popleft()
        for edge in adj.get(node, []):
            if edge["type"] == "exhibit_dep" and not include_exhibits and node_type(target) != "exhibit":
                continue
            nxt = edge["dst"]
            if nxt in visited:
                continue
            visited.add(nxt)
            prev[nxt] = (node, edge)
            if nxt == target:
                nodes = [target]
                edge_types: list[str] = []
                cur = target
                while cur in prev:
                    parent, edge = prev[cur]
                    edge_types.append(edge["type"])
                    nodes.append(parent)
                    cur = parent
                nodes.reverse()
                edge_types.reverse()
                return {"nodes": nodes, "edge_types": edge_types, "seed": nodes[0]}
            queue.append(nxt)
    return None


def seed_nodes(data: dict[str, Any]) -> tuple[list[str], set[str], set[str]]:
    channels: list[str] = []
    terminals: list[str] = []
    for target in data["change"]["targets"]:
        if target["kind"] == "channel":
            channels.append(target["channel_id"])
        else:
            terminals.append(target["terminal_id"])
    seeds = channels + terminals
    return seeds, set(channels), set(terminals)


def analyze_impact(data: dict[str, Any]) -> dict[str, Any]:
    idx = topology_indexes(data)
    edges = build_edges(data)
    adj = build_adjacency(edges)
    seeds, seed_channels, seed_terminals = seed_nodes(data)

    device_adj = adj
    reached_devices = bfs_reachable(seeds, device_adj, include_exhibits=False)

    direct_terminal_ids: set[str] = set(seed_terminals)
    for cid in seed_channels:
        for tid in idx["subscribers_by_channel"].get(cid, []):
            direct_terminal_ids.add(tid)

    terminal_impacts: list[dict[str, Any]] = []
    for term in data["terminals"]["terminals"]:
        tid = term["terminal_id"]
        reached = tid in reached_devices
        if not reached:
            impact_class = "unaffected"
        elif tid in direct_terminal_ids:
            impact_class = "direct"
        else:
            impact_class = "indirect"
        paths: list[dict[str, Any]] = []
        if reached:
            for seed in seeds:
                path = shortest_path([seed], tid, adj, include_exhibits=False)
                if path is not None:
                    paths.append(path)
            paths.sort(key=lambda p: (len(p["nodes"]), p["nodes"]))
            # 去重相同节点序列
            unique_paths: list[dict[str, Any]] = []
            seen_seq: set[tuple[str, ...]] = set()
            for path in paths:
                seq = tuple(path["nodes"])
                if seq not in seen_seq:
                    seen_seq.add(seq)
                    unique_paths.append(path)
            paths = unique_paths[:4]
        terminal_impacts.append({
            "terminal_id": tid,
            "zone": term["zone"],
            "role": term.get("role", "lamp"),
            "report_period_ticks": term["report_period_ticks"],
            "subscribed_channels": list(term["subscribed_channels"]),
            "affected": reached,
            "impact_class": impact_class,
            "propagation_paths": paths,
        })

    exhibit_impacts: list[dict[str, Any]] = []
    for exhibit in data["exhibits"]["exhibits"]:
        eid = exhibit["exhibit_id"]
        deps = idx["deps_by_exhibit"].get(eid, [])
        binding_paths: list[dict[str, Any]] = []
        affected_bindings: list[dict[str, Any]] = []
        for dep in deps:
            tid, cid = dep["terminal_id"], dep["channel_id"]
            binding_reached = tid in reached_devices or cid in reached_devices
            if not binding_reached:
                continue
            path = shortest_path(seeds, tid, adj, include_exhibits=False)
            if path is None and cid in reached_devices:
                path = shortest_path(seeds, cid, adj, include_exhibits=False)
            if path is not None:
                full_nodes = path["nodes"] + [eid]
                full_edge_types = path["edge_types"] + ["exhibit_dep"]
                binding_paths.append({
                    "seed": path["seed"],
                    "nodes": full_nodes,
                    "edge_types": full_edge_types,
                    "binding": {"terminal_id": tid, "channel_id": cid, "weight": dep["weight"]},
                    "path_text": " → ".join(full_nodes),
                })
            affected_bindings.append({"terminal_id": tid, "channel_id": cid, "weight": dep["weight"]})
        affected = bool(binding_paths)
        direct = any(
            b["terminal_id"] in direct_terminal_ids
            or b["channel_id"] in seed_channels
            for b in affected_bindings
        )
        exhibit_impacts.append({
            "exhibit_id": eid,
            "name": exhibit.get("name", eid),
            "zone": exhibit["zone"],
            "design_lux": exhibit["design_lux"],
            "affected": affected,
            "impact_class": "direct" if direct else ("indirect" if affected else "unaffected"),
            "affected_bindings": affected_bindings,
            "propagation_paths": binding_paths,
        })

    nodes: list[dict[str, str]] = []
    for term in data["terminals"]["terminals"]:
        nodes.append({"id": term["terminal_id"], "type": "terminal", "zone": term["zone"],
                      "label": term.get("name", term["terminal_id"])})
    for channel in data["channels"]["channels"]:
        nodes.append({"id": channel["channel_id"], "type": "channel", "zone": channel["zone"],
                      "label": channel.get("name", channel["channel_id"])})
    for exhibit in data["exhibits"]["exhibits"]:
        nodes.append({"id": exhibit["exhibit_id"], "type": "exhibit", "zone": exhibit["zone"],
                      "label": exhibit.get("name", exhibit["exhibit_id"])})

    return {
        "seed_nodes": [{"id": s, "type": node_type(s)} for s in seeds],
        "direct_terminal_ids": sorted(direct_terminal_ids),
        "reached_terminal_ids": sorted(t for t in reached_devices if node_type(t) == "terminal"),
        "reached_channel_ids": sorted(c for c in reached_devices if node_type(c) == "channel"),
        "nodes": nodes,
        "edges": edges,
        "terminal_impacts": terminal_impacts,
        "exhibit_impacts": exhibit_impacts,
    }
