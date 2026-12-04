"""割点移除后的备用路由枚举与排序。"""

from . import ROLE_SHORE

MAX_PATHS = 8


def enumerate_paths(adj, source, targets, forbidden=None, max_paths=MAX_PATHS):
    """在 adj 上枚举 source -> 任一 target 的简单路径，跳过 forbidden 节点。

    按发现顺序保留前 max_paths 条；权重为 0 的边不纳入可用路由。
    """
    forbidden = set(forbidden or [])
    target_set = set(targets)
    results = []

    def dfs(cur, path, visited):
        if len(results) >= max_paths:
            return
        if cur != source and cur in target_set:
            results.append(list(path))
            return
        for nxt, edge in adj.get(cur, []):
            if nxt in visited or nxt in forbidden or edge.weight <= 0:
                continue
            visited.add(nxt)
            path.append(nxt)
            dfs(nxt, path, visited)
            path.pop()
            visited.remove(nxt)

    if source not in forbidden:
        dfs(source, [source], {source})
    return results


def path_bandwidth(adj, path):
    bottleneck = float("inf")
    for u, v in zip(path, path[1:]):
        edge = _edge_between(adj, u, v)
        bottleneck = min(bottleneck, edge.bandwidth)
    return 0.0 if bottleneck == float("inf") else bottleneck


def _edge_between(adj, u, v):
    for nxt, edge in adj[u]:
        if nxt == v:
            return edge
    raise KeyError(f"邻接表中找不到边 {u}-{v}")


def rank_routes(topo, adj, terminal_id, shore_ids, cut_set, removed_node):
    """枚举并排序备用路由，返回带排序键的建议列表。"""
    paths = enumerate_paths(
        adj, terminal_id, shore_ids, forbidden={removed_node}
    )
    ranked = []
    for order, path in enumerate(paths, start=1):
        bottleneck = round(path_bandwidth(adj, path), 2)
        other_cuts_on_path = sorted(
            n for n in path[1:-1] if n in cut_set and n != removed_node
        )
        ranked.append(
            {
                "rank": order,
                "terminal": terminal_id,
                "node_sequence": path,
                "hop_count": len(path) - 1,
                "bottleneck_mbps": bottleneck,
                "passes_other_cut": bool(other_cuts_on_path),
                "other_cut_nodes": other_cuts_on_path,
                "sort_key": [
                    len(path) - 1,
                    -bottleneck,
                    1 if other_cuts_on_path else 0,
                ],
            }
        )
    ranked.sort(key=lambda r: (r["sort_key"], r["node_sequence"]))
    for new_rank, item in enumerate(ranked, start=1):
        item["rank"] = new_rank
    return ranked


def shore_ids_of(topo, active_nodes=None):
    pool = set(topo.nodes) if active_nodes is None else set(active_nodes)
    return sorted(
        nid for nid in pool if topo.nodes[nid].role == ROLE_SHORE
    )
