"""统一网格上的连通分量标注与区域邻接图。

连通采用 4-连通，分量编号按行扫描首次出现顺序确定，保证确定性。
邻接边记录相邻分量的类别、像素接触数量以及跨越的拼接缝编号。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .constants import CLASS_NAME


class _UnionFind:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, x: int) -> int:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != x:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def label_components(cat: np.ndarray) -> tuple[np.ndarray, int]:
    """返回与输入同形的分量标签（1..N）和分量数量。"""
    h, w = cat.shape
    flat = cat.reshape(-1).astype(np.int64)
    uf = _UnionFind(h * w)
    for r in range(h):
        for c in range(w):
            idx = r * w + c
            if r > 0 and flat[idx] == flat[idx - w]:
                uf.union(idx, idx - w)
            if c > 0 and flat[idx] == flat[idx - 1]:
                uf.union(idx, idx - 1)

    roots = [uf.find(i) for i in range(h * w)]
    root_to_label: dict[int, int] = {}
    labels = np.zeros(h * w, dtype=np.int64)
    next_label = 1
    for i, root in enumerate(roots):
        if root not in root_to_label:
            root_to_label[root] = next_label
            next_label += 1
        labels[i] = root_to_label[root]
    return labels.reshape(h, w), next_label - 1


@dataclass
class ComponentInfo:
    comp_id: int
    class_id: int
    area: int
    bbox: tuple[int, int, int, int]
    seams: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "comp_id": self.comp_id,
            "class": CLASS_NAME[self.class_id],
            "class_id": self.class_id,
            "area": self.area,
            "bbox": list(self.bbox),
            "seams": list(self.seams),
        }


@dataclass
class Edge:
    comp_a: int
    comp_b: int
    class_a: int
    class_b: int
    contact_pixels: int
    seams: list[int] = field(default_factory=list)

    @property
    def crosses_seam(self) -> bool:
        return bool(self.seams)

    def to_dict(self) -> dict:
        return {
            "comp_a": self.comp_a,
            "comp_b": self.comp_b,
            "class_a": CLASS_NAME[self.class_a],
            "class_b": CLASS_NAME[self.class_b],
            "contact_pixels": self.contact_pixels,
            "seams": list(self.seams),
            "crosses_seam": self.crosses_seam,
        }


def _seam_lookup(seams):
    vertical: dict[int, list[int]] = {}
    horizontal: dict[int, list[int]] = {}
    for seam in seams:
        target = vertical if seam.orientation == "vertical" else horizontal
        target.setdefault(seam.position, []).append(seam.seam_index)
    for mapping in (vertical, horizontal):
        for key in mapping:
            mapping[key].sort()
    return vertical, horizontal


def build_region_graph(cat: np.ndarray, seams):
    """构建连通分量表与邻接关系表。"""
    labels, n = label_components(cat)
    h, w = cat.shape
    vertical, horizontal = _seam_lookup(seams)

    infos: dict[int, ComponentInfo] = {}
    for comp_id in range(1, n + 1):
        ys, xs = np.where(labels == comp_id)
        class_id = int(cat[ys[0], xs[0]])
        infos[comp_id] = ComponentInfo(
            comp_id, class_id, int(ys.size),
            (int(ys.min()), int(xs.min()),
             int(ys.max()) + 1, int(xs.max()) + 1),
        )

    edges: dict[tuple[int, int], Edge] = {}
    seam_components: dict[int, set[int]] = {}

    def seam_index_vertical(col_boundary: int, row: int) -> int | None:
        if col_boundary not in vertical:
            return None
        group = vertical[col_boundary]
        block_row = min(row // col_boundary, len(group) - 1)
        return group[block_row]

    def seam_index_horizontal(row_boundary: int, col: int) -> int | None:
        if row_boundary not in horizontal:
            return None
        group = horizontal[row_boundary]
        block_col = min(col // row_boundary, len(group) - 1)
        return group[block_col]

    def register(comp_a: int, comp_b: int, seam_index):
        key = (min(comp_a, comp_b), max(comp_a, comp_b))
        if key not in edges:
            edges[key] = Edge(
                key[0], key[1],
                infos[key[0]].class_id, infos[key[1]].class_id, 0,
            )
        edge = edges[key]
        edge.contact_pixels += 1
        if seam_index is not None and seam_index not in edge.seams:
            edge.seams.append(seam_index)
            seam_components.setdefault(seam_index, set()).update(key)

    for r in range(h):
        for c in range(w):
            comp = labels[r, c]
            if c + 1 < w:
                other = labels[r, c + 1]
                if other != comp:
                    register(comp, other, seam_index_vertical(c + 1, r))
            if r + 1 < h:
                other = labels[r + 1, c]
            if r + 1 < h and other != comp:
                register(comp, other, seam_index_horizontal(r + 1, c))

    for seam_index, comps in seam_components.items():
        for comp_id in comps:
            if seam_index not in infos[comp_id].seams:
                infos[comp_id].seams.append(seam_index)

    component_table = [infos[i].to_dict() for i in sorted(infos)]
    edge_table = [edges[k].to_dict() for k in sorted(edges)]
    return labels, component_table, edge_table
