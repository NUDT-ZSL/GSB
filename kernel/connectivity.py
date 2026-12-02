"""连通分量与入口可达性求解（并查集 + BFS，无外部图库）。

通行带定义与布局生成阶段完全一致（kernel.rules）。
"""

from collections import deque

from .rules import edge_cost, edge_traversable, is_passable


def _components(scene, canopy):
    parent = {}

    def find(item):
        root = item
        while parent[root] != root:
            root = parent[root]
        while parent[item] != root:
            parent[item], item = root, parent[item]
        return root

    for bid in sorted(scene.blocks):
        if is_passable(scene.blocks[bid], scene.rules):
            parent[bid] = bid
    for bid in sorted(parent):
        block = scene.blocks[bid]
        for nb in scene.neighbors4(block):
            if nb.block_id in parent and edge_traversable(block, nb, canopy, scene.rules):
                ra, rb = find(bid), find(nb.block_id)
                if ra != rb:
                    if rb < ra:
                        ra, rb = rb, ra
                    parent[rb] = ra
    groups = {}
    for bid in sorted(parent):
        groups.setdefault(find(bid), []).append(bid)
    ordered = sorted(groups.values(), key=lambda members: members[0])
    comp_of = {}
    components = {}
    for idx, members in enumerate(ordered, start=1):
        cid = "C%d" % idx
        components[cid] = members
        for bid in members:
            comp_of[bid] = cid
    return comp_of, components


def _bfs_distances(scene, canopy, start_bid):
    dist = {start_bid: 0}
    queue = deque([start_bid])
    while queue:
        bid = queue.popleft()
        block = scene.blocks[bid]
        for nb in scene.neighbors4(block):
            if nb.block_id in dist:
                continue
            if edge_traversable(block, nb, canopy, scene.rules):
                dist[nb.block_id] = dist[bid] + 1
                queue.append(nb.block_id)
    return dist


def _nearest_blocking_edge(scene, canopy, spot_bid, comp_members, comp_of):
    """在景点所在分量边界上找最近的阻断边（因通行代价超限被切断的可通行带边）。"""
    dist = _bfs_distances(scene, canopy, spot_bid)
    members = set(comp_members)
    best_key = None
    best_edge = None
    for bid in sorted(members):
        block = scene.blocks[bid]
        for nb in scene.neighbors4(block):
            if nb.block_id in members or not is_passable(nb, scene.rules):
                continue
            cost = edge_cost(block, nb, canopy, scene.rules)
            if cost <= scene.rules["max_traversable_cost"]:
                continue
            key = (dist.get(bid, 1 << 30), bid, nb.block_id)
            if best_key is None or key < best_key:
                best_key = key
                best_edge = {
                    "from": bid,
                    "to": nb.block_id,
                    "cost": cost,
                    "component": comp_of[bid],
                    "far_component": comp_of.get(nb.block_id),
                }
    return best_edge


def solve_reachability(scene, canopy):
    """输出每个景点的可达性、所属分量内入口集合与最近阻断边。"""
    comp_of, components = _components(scene, canopy)
    entrance_comp = {}
    for eid in sorted(scene.entrances):
        cid = comp_of.get(scene.entrances[eid])
        if cid is not None:
            entrance_comp.setdefault(cid, []).append(eid)

    spots_out = []
    for sid in sorted(scene.spots):
        bid = scene.spots[sid]
        cid = comp_of.get(bid)
        if cid is None:
            spots_out.append({
                "spot": sid, "reachable": False, "entrances": [],
                "component": None, "blocking_edge": None,
            })
            continue
        entrances = entrance_comp.get(cid, [])
        entry = {
            "spot": sid,
            "reachable": bool(entrances),
            "entrances": entrances,
            "component": cid,
            "blocking_edge": None,
        }
        if not entrances:
            entry["blocking_edge"] = _nearest_blocking_edge(
                scene, canopy, bid, components[cid], comp_of)
        spots_out.append(entry)
    return {"components": components, "spots": spots_out}


def blocked_edges(scene, canopy, comp_of=None):
    """当月全部阻断边清单（诊断视图用），与连通求解共用同一边定义。"""
    if comp_of is None:
        comp_of, _ = _components(scene, canopy)
    edges = []
    for bid in sorted(scene.blocks):
        block = scene.blocks[bid]
        if not is_passable(block, scene.rules):
            continue
        for nb in scene.neighbors4(block):
            if nb.block_id <= bid or not is_passable(nb, scene.rules):
                continue
            cost = edge_cost(block, nb, canopy, scene.rules)
            if cost > scene.rules["max_traversable_cost"]:
                edges.append({
                    "from": bid,
                    "to": nb.block_id,
                    "cost": cost,
                    "components": sorted(
                        {comp_of.get(bid), comp_of.get(nb.block_id)} - {None}),
                })
    return edges
