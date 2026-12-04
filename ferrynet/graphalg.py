"""连通分量与割点相关的图算法（并查集 / BFS / Tarjan）。"""

import sys


class DSU:
    """带路径压缩与按秩合并的并查集。"""

    def __init__(self, members):
        self.parent = {m: m for m in members}
        self.rank = {m: 0 for m in members}

    def find(self, x):
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != x:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1

    def groups(self):
        buckets = {}
        for member in self.parent:
            buckets.setdefault(self.find(member), []).append(member)
        return [sorted(members) for members in buckets.values()]


def components_dsu(nodes, edges):
    """并查集实现的连通分量划分。edges 中每条边使用 (u, v) 或对象属性。"""
    dsu = DSU(nodes)
    for edge in edges:
        u, v = _ends(edge)
        dsu.union(u, v)
    return dsu.groups()


def components_bfs(nodes, edges):
    """广度优先实现的连通分量划分。"""
    adj = {n: [] for n in nodes}
    for edge in edges:
        u, v = _ends(edge)
        adj[u].append(v)
        adj[v].append(u)
    seen = set()
    groups = []
    for start in sorted(nodes):
        if start in seen:
            continue
        queue = [start]
        seen.add(start)
        members = []
        head = 0
        while head < len(queue):
            cur = queue[head]
            head += 1
            members.append(cur)
            for nxt in sorted(adj[cur]):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        groups.append(sorted(members))
    return groups


def _ends(edge):
    if isinstance(edge, tuple):
        return edge[0], edge[1]
    return edge.u, edge.v


def canonical_partition(groups):
    """把分量划分规范化为可比较的元组（分量内排序、整体按最小成员排序）。"""
    normalized = [tuple(sorted(g)) for g in groups]
    return tuple(sorted(normalized, key=lambda g: (g[0], len(g))))


def compare_partitions(groups_a, groups_b):
    """比较两种分量划分；一致返回 None，否则返回首个分歧分量信息。"""
    set_a = {frozenset(g) for g in groups_a}
    set_b = {frozenset(g) for g in groups_b}
    if set_a == set_b:
        return None
    first_a = sorted((g for g in set_a if g not in set_b), key=lambda g: min(g))
    first_b = sorted((g for g in set_b if g not in set_a), key=lambda g: min(g))
    return {
        "dsu_members": sorted(first_a[0]) if first_a else [],
        "bfs_members": sorted(first_b[0]) if first_b else [],
    }


def tarjan_articulation(nodes, edges):
    """Tarjan 算法求无向图割点，返回割点集合（作为第三方独立实现供真值/校验使用）。"""
    adj = {n: [] for n in nodes}
    for edge in edges:
        u, v = _ends(edge)
        adj[u].append(v)
        adj[v].append(u)
    disc = {}
    low = {}
    timer = [0]
    cut = set()
    sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))

    def dfs(v, parent):
        timer[0] += 1
        disc[v] = low[v] = timer[0]
        children = 0
        for w in sorted(adj[v]):
            if w == parent:
                continue
            if w in disc:
                low[v] = min(low[v], disc[w])
            else:
                children += 1
                dfs(w, v)
                low[v] = min(low[v], low[w])
                if parent is not None and low[w] >= disc[v]:
                    cut.add(v)
        if parent is None and children > 1:
            cut.add(v)

    for root in sorted(nodes):
        if root not in disc:
            dfs(root, None)
    return cut


def remove_node(node_id, nodes, edges):
    """返回移除节点后的节点集合与边列表。"""
    remaining_nodes = [n for n in nodes if n != node_id]
    remaining_edges = [e for e in edges if node_id not in _ends(e)]
    return remaining_nodes, remaining_edges


def cross_check_components(node_id, nodes, edges):
    """对移除 node_id 后的图同时用并查集与 BFS 计算分量并交叉比对。"""
    rn, re_ = remove_node(node_id, nodes, edges)
    groups_dsu = components_dsu(rn, re_)
    groups_bfs = components_bfs(rn, re_)
    return groups_dsu, groups_bfs, compare_partitions(groups_dsu, groups_bfs)
