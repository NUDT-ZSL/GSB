"""缺陷修复：伪连接最小代价割、断裂最小代价补。

- 最小代价割用最大流（Dinic）在道路像素节点上求最小割，把跨越水系的伪道路
  割开并改写为水系，割值即修复代价；
- 最小代价补在水平缝两侧水系分量之间用 Dijkstra 求最低代价补全路径，
  把路径像素改写为水系，路径累计代价即修复代价。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

import numpy as np

from .constants import ROAD, WATER
from .graph import label_components


@dataclass
class RepairRecord:
    repair_id: str
    candidate_id: str
    kind: str
    method: str
    cost: float
    affected_pixels: int
    changed_to: int
    bbox: tuple[int, int, int, int]
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "repair_id": self.repair_id,
            "candidate_id": self.candidate_id,
            "kind": self.kind,
            "method": self.method,
            "cost": round(self.cost, 4),
            "affected_pixels": self.affected_pixels,
            "changed_to": int(self.changed_to),
            "bbox": list(self.bbox),
            "detail": self.detail,
        }


class _Dinic:
    def __init__(self, n):
        self.n = n
        self.graph = [[] for _ in range(n)]

    def add_edge(self, u, v, cap):
        self.graph[u].append([v, cap, len(self.graph[v])])
        self.graph[v].append([u, 0.0, len(self.graph[u]) - 1])

    def _bfs(self, source, sink):
        self.level = [-1] * self.n
        self.level[source] = 0
        queue = [source]
        for u in queue:
            for v, cap, _ in self.graph[u]:
                if cap > 0 and self.level[v] < 0:
                    self.level[v] = self.level[u] + 1
                    queue.append(v)
        return self.level[sink] >= 0

    def _dfs(self, u, sink, pushed):
        if u == sink:
            return pushed
        while self.it[u] < len(self.graph[u]):
            edge = self.graph[u][self.it[u]]
            v, cap, rev = edge
            if cap > 0 and self.level[v] == self.level[u] + 1:
                flow = self._dfs(v, sink, min(pushed, cap))
                if flow > 0:
                    edge[1] -= flow
                    self.graph[v][rev][1] += flow
                    return flow
            self.it[u] += 1
        return 0.0

    def max_flow(self, source, sink):
        flow = 0.0
        inf = float("inf")
        while self._bfs(source, sink):
            self.it = [0] * self.n
            while True:
                pushed = self._dfs(source, sink, inf)
                if pushed <= 0:
                    break
                flow += pushed
        return flow


def _road_node_weight(elev: np.ndarray) -> float:
    """把道路像素改写为水系的代价：高程越低越像伪桥，代价越小。"""
    return float(max(0.1, 1.0 + 0.15 * (elev - 10.0)))


def _repair_pseudo(cat, elev, candidate):
    r0, c0, r1, c1 = candidate.bbox
    pad = 4
    r0p, r1p = max(0, r0 - pad), min(cat.shape[0], r1 + pad)
    c0p, c1p = max(0, c0 - pad), min(cat.shape[1], c1 + pad)
    h, w = cat.shape
    # 候选 ROI 内与水系相邻的道路像素（伪桥像素）。
    bridge = set()
    for r in range(r0p, r1p):
        for c in range(c0p, c1p):
            if cat[r, c] != ROAD:
                continue
            for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                rr, cc = r + dr, c + dc
                if 0 <= rr < h and 0 <= cc < w and cat[rr, cc] == WATER:
                    bridge.add((r, c))
                    break
    if not bridge:
        return None

    # 河道列范围：限定在候选框列（拼接缝附近河道），避免纳入绕行河段。
    c_min, c_max = c0, c1 - 1

    # 最小代价割：拆点网络，节点容量为像素改写代价；
    # 终端取河道列范围之外的两岸道路，确保割集恰为跨河伪桥。
    road_set = {
        (r, c) for r in range(r0p, r1p) for c in range(c0p, c1p)
        if cat[r, c] == ROAD
    }
    west = {p for p in road_set if p[1] < c_min}
    east = {p for p in road_set if p[1] > c_max}
    if not west or not east:
        changed = sorted(bridge)
    else:
        nodes = sorted(road_set)
        index = {pos: i for i, pos in enumerate(nodes)}
        n = len(nodes)
        source, sink = 2 * n, 2 * n + 1
        dinic = _Dinic(2 * n + 2)
        inf = 1e6
        for pos, node in index.items():
            dinic.add_edge(2 * node, 2 * node + 1,
                           _road_node_weight(elev[pos]))
        for pos, node in index.items():
            r, c = pos
            for dr, dc in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                nxt = (r + dr, c + dc)
                if nxt in index:
                    dinic.add_edge(2 * node + 1, 2 * index[nxt], inf)
        for pos in west:
            dinic.add_edge(source, 2 * index[pos], inf)
        for pos in east:
            dinic.add_edge(2 * index[pos] + 1, sink, inf)
        dinic.max_flow(source, sink)

        reachable = [False] * dinic.n
        reachable[source] = True
        queue = [source]
        for u in queue:
            for v, cap, _ in dinic.graph[u]:
                if cap > 0 and not reachable[v]:
                    reachable[v] = True
                    queue.append(v)
        changed = [pos for pos, node in index.items()
                   if not reachable[2 * node]]
        if not changed:
            changed = sorted(bridge)
        # 最小割可能只切断部分带宽；补齐候选列内每个道路行的伪桥像素，
        # 保证跨河伪桥在每个道路行都被断开，且不动两岸终端。
        for r in range(r0p, r1p):
            for c in range(c_min, c_max + 1):
                if cat[r, c] == ROAD and (r, c) not in changed:
                    changed.append((r, c))
        changed = sorted(set(changed))
    total = 0.0
    for r, c in changed:
        total += _road_node_weight(elev[r, c])
        cat[r, c] = WATER

    rows = [p[0] for p in changed]
    cols = [p[1] for p in changed]
    bbox = (min(rows), min(cols), max(rows) + 1, max(cols) + 1)
    return RepairRecord(
        repair_id="", candidate_id=candidate.candidate_id, kind="pseudo",
        method="min_cost_cut_maxflow", cost=total,
        affected_pixels=len(changed), changed_to=WATER, bbox=bbox,
        detail={"terminal_sets": ["road_west_bank", "road_east_bank"],
                "bridge_pixel_count": len(bridge)},
    )


def _repair_fracture(cat, elev, candidate):
    r0, c0, r1, c1 = candidate.bbox
    labels, _ = label_components(cat)
    h, w = cat.shape
    # 水平缝位置取候选框中心行；搜索带宽略大于候选框以覆盖横向错位。
    position = candidate.center[0]
    band = (r1 - r0) + 4

    def passable(r, c):
        return cat[r, c] != ROAD

    def weight(r, c):
        if cat[r, c] == WATER:
            return 1.0
        return 3.0 + 0.2 * abs(float(elev[r, c]) - 12.0)

    def dijkstra(start, goal):
        dist = {start: 0.0}
        prev = {start: None}
        heap = [(0.0, start)]
        while heap:
            d, (r, c) = heapq.heappop(heap)
            if (r, c) == goal:
                break
            if d > dist.get((r, c), float("inf")):
                continue
            for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nr, nc = r + dr, c + dc
                if not (0 <= nr < h and 0 <= nc < w) or not passable(nr, nc):
                    continue
                nd = d + weight(nr, nc)
                if nd < dist.get((nr, nc), float("inf")):
                    dist[(nr, nc)] = nd
                    prev[(nr, nc)] = (r, c)
                    heapq.heappush(heap, (nd, (nr, nc)))
        if goal not in prev:
            return None
        path = []
        node = goal
        while node is not None:
            path.append(node)
            node = prev[node]
        path.reverse()
        return path

    # 在缝上、下带宽内收集水系像素并按连通分量分组（与检测口径一致）。
    upper_groups: dict[int, list] = {}
    lower_groups: dict[int, list] = {}
    for c in range(w):
        for r in range(max(0, position - band), position):
            if cat[r, c] == WATER:
                upper_groups.setdefault(int(labels[r, c]), []).append((r, c))
                break
        for r in range(position, min(h, position + band)):
            if cat[r, c] == WATER:
                lower_groups.setdefault(int(labels[r, c]), []).append((r, c))
                break
    if not upper_groups or not lower_groups:
        return None

    # 对每个上方水系分量，找列向最近的异名下分量补全（同分量说明已连通，跳过）。
    changed, all_paths, total = [], [], 0.0
    handled_pairs = set()
    for up_label, up_cells in upper_groups.items():
        up_centroid_col = float(np.mean([c for _, c in up_cells]))
        candidates_lb = [lb for lb in lower_groups if lb != up_label]
        if not candidates_lb:
            continue
        target_label = min(
            candidates_lb,
            key=lambda lb: abs(
                np.mean([c for _, c in lower_groups[lb]]) - up_centroid_col
            ),
        )
        pair = tuple(sorted((up_label, target_label)))
        if pair in handled_pairs:
            continue
        handled_pairs.add(pair)
        start = min(up_cells, key=lambda p: abs(p[1] - up_centroid_col))
        goal = min(
            lower_groups[target_label],
            key=lambda p: abs(p[1] - start[1]),
        )
        path = dijkstra(start, goal)
        if path is None:
            continue
        all_paths.append(path)
        for pos in path:
            if cat[pos] != WATER:
                changed.append(pos)
                total += weight(*pos)
                cat[pos] = WATER
    if not all_paths:
        return None

    path_cells = [pos for path in all_paths for pos in path]
    rows = [p[0] for p in path_cells]
    cols = [p[1] for p in path_cells]
    bbox = (min(rows), min(cols), max(rows) + 1, max(cols) + 1)
    return RepairRecord(
        repair_id="", candidate_id=candidate.candidate_id, kind="fracture",
        method="min_cost_fill_dijkstra", cost=total,
        affected_pixels=len(changed), changed_to=WATER, bbox=bbox,
        detail={"path_count": len(all_paths),
                "path_length_px": len(path_cells)},
    )


def apply_repairs(cat, elev, candidates):
    """按候选顺序修复并返回修复后的类别栅格（复制，不修改输入）。"""
    repaired = cat.copy()
    records = []
    for candidate in candidates:
        if candidate.kind == "pseudo":
            record = _repair_pseudo(repaired, elev, candidate)
        else:
            record = _repair_fracture(repaired, elev, candidate)
        if record is not None:
            records.append(record)
    records.sort(key=lambda rec: (rec.kind, rec.candidate_id))
    for i, record in enumerate(records, start=1):
        record.repair_id = f"R-{record.kind.upper()}-{i:02d}"
    total_cost = sum(rec.cost for rec in records)
    total_pixels = sum(rec.affected_pixels for rec in records)
    summary = {
        "repair_count": len(records),
        "total_cost": round(total_cost, 4),
        "total_affected_pixels": total_pixels,
    }
    return repaired, [rec.to_dict() for rec in records], summary
