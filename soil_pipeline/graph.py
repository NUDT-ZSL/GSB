"""带距离权重的空间邻接图、图拉普拉斯谱嵌入与连通分量处理。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components

from .ledger_loader import LoadResult


@dataclass
class EdgeRecord:
    edge_id: str
    sample_id_a: str
    sample_id_b: str
    distance_m: float
    weight: float
    source: str = "ledger"

    def as_row(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "source": self.source,
            "sample_id_a": self.sample_id_a,
            "sample_id_b": self.sample_id_b,
            "distance_m": round(self.distance_m, 6),
            "weight": round(self.weight, 10),
        }


@dataclass
class GraphData:
    sample_ids: list[str]
    coords: np.ndarray
    edges: list[EdgeRecord]
    weight_scale_m: float
    w_matrix: np.ndarray
    degree: np.ndarray
    unweighted_degree: np.ndarray
    components: np.ndarray
    component_members: list[list[int]]
    laplacian_sym: np.ndarray
    eigvals: np.ndarray
    eigvecs: np.ndarray
    embed_spec: np.ndarray
    embed_nontrivial: np.ndarray
    local_embeddings: dict[int, np.ndarray] = field(default_factory=dict)
    local_eigvals: dict[int, np.ndarray] = field(default_factory=dict)

    @property
    def n_components(self) -> int:
        return len(self.component_members)

    def neighbors(self, index: int) -> list[tuple[int, float, float, str]]:
        """返回 (邻点下标, 权重, 距离, edge_id)，按权重降序。"""
        result = []
        for edge in self.edges:
            ia = self.sample_ids.index(edge.sample_id_a) if edge.sample_id_a in self.sample_ids else -1
            ib = self.sample_ids.index(edge.sample_id_b) if edge.sample_id_b in self.sample_ids else -1
            if ia == index:
                result.append((ib, edge.weight, edge.distance_m, edge.edge_id))
            elif ib == index:
                result.append((ia, edge.weight, edge.distance_m, edge.edge_id))
        result.sort(key=lambda item: item[1], reverse=True)
        return result


def gaussian_weight(distance: float, scale: float) -> float:
    return float(np.exp(-((distance / scale) ** 2)))


def build_graph(load_result: LoadResult, cfg: dict[str, Any]) -> GraphData:
    """从通过校验的台账邻接边构建无向加权图并计算谱嵌入。"""
    graph_cfg = cfg["graph"]
    sample_ids = [sample.sample_id for sample in load_result.samples]
    n = len(sample_ids)
    index = {sid: i for i, sid in enumerate(sample_ids)}
    coords = np.array([[sample.x, sample.y] for sample in load_result.samples], dtype=float)

    # 距离与权重尺度
    raw_edges = load_result.usable_edges()
    distances = []
    pair_distance: dict[tuple[str, str], float] = {}
    for edge in raw_edges:
        d = float(np.hypot(
            load_result.samples[index[edge.sample_id_a]].x
            - load_result.samples[index[edge.sample_id_b]].x,
            load_result.samples[index[edge.sample_id_a]].y
            - load_result.samples[index[edge.sample_id_b]].y,
        ))
        pair = tuple(sorted((edge.sample_id_a, edge.sample_id_b)))
        pair_distance[pair] = d
        distances.append(d)

    scale_setting = graph_cfg.get("weight_scale", "median_edge_distance")
    fixed_scale = graph_cfg.get("weight_scale_fixed_m")
    if fixed_scale is not None:
        scale = float(fixed_scale)
    elif scale_setting == "median_edge_distance" and distances:
        scale = float(np.median(distances))
    else:
        if n > 1:
            all_d = np.sqrt(((coords[:, None, :] - coords[None, :, :]) ** 2).sum(axis=2))
            scale = float(np.median(all_d[np.triu_indices(n, k=1)]))
        else:
            scale = 100.0
    scale = max(scale, 1e-6)

    # 去重邻接边（同一无向对保留一条，edge_id 取最先登记的）
    edges: list[EdgeRecord] = []
    seen_pairs: set[tuple[str, str]] = set()
    w_matrix = np.zeros((n, n), dtype=float)
    for edge in raw_edges:
        pair = tuple(sorted((edge.sample_id_a, edge.sample_id_b)))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        d = pair_distance[pair]
        weight = gaussian_weight(d, scale) if graph_cfg.get("weight_function", "gaussian") == "gaussian" \
            else 1.0 / (1.0 + d / scale)
        ia, ib = index[pair[0]], index[pair[1]]
        w_matrix[ia, ib] = weight
        w_matrix[ib, ia] = weight
        edges.append(EdgeRecord(
            edge_id=edge.edge_id, sample_id_a=pair[0], sample_id_b=pair[1],
            distance_m=d, weight=weight, source="ledger",
        ))

    degree = w_matrix.sum(axis=1)
    unweighted_degree = (w_matrix > 0).sum(axis=1).astype(int)
    sparse_w = sparse.csr_matrix(w_matrix)
    n_components, component_labels = connected_components(sparse_w, directed=False)
    component_members = [
        [i for i in range(n) if component_labels[i] == comp]
        for comp in range(n_components)
    ]

    # 归一化图拉普拉斯 L_sym = I - D^{-1/2} W D^{-1/2}
    d_inv_sqrt = np.zeros(n, dtype=float)
    active = degree > 0
    d_inv_sqrt[active] = 1.0 / np.sqrt(degree[active])
    d_half = np.diag(d_inv_sqrt)
    laplacian_sym = np.eye(n) - d_half @ w_matrix @ d_half
    laplacian_sym = (laplacian_sym + laplacian_sym.T) / 2.0
    # 零度孤立点的归一化拉普拉斯对角约定为 0（否则 I 项会留下错误的对角 1）
    for i in np.where(degree <= 0)[0]:
        laplacian_sym[i, i] = 0.0

    eigvals, eigvecs = np.linalg.eigh(laplacian_sym)
    dim = min(int(graph_cfg.get("embedding_dim", 8)), n)
    embed_spec = eigvecs[:, :dim].copy()

    tol = float(graph_cfg.get("eig_tol", 1e-9))
    nontrivial_mask = eigvals > tol
    nontriv_vecs = eigvecs[:, nontrivial_mask]
    embed_nontrivial = np.zeros((n, dim), dtype=float)
    take = min(dim, nontriv_vecs.shape[1])
    embed_nontrivial[:, :take] = nontriv_vecs[:, :take]

    # 不连通时按分量分别嵌入（各分量独立的局部谱基，跨分量坐标不可直接比较）
    local_embeddings: dict[int, np.ndarray] = {}
    local_eigvals: dict[int, np.ndarray] = {}
    for comp, members in enumerate(component_members):
        size = len(members)
        local_embed = np.zeros((size, dim), dtype=float)
        if size >= 2:
            sub_w = w_matrix[np.ix_(members, members)]
            sub_deg = sub_w.sum(axis=1)
            sub_d_inv = np.zeros(size)
            sub_active = sub_deg > 0
            sub_d_inv[sub_active] = 1.0 / np.sqrt(sub_deg[sub_active])
            sub_l = np.eye(size) - np.diag(sub_d_inv) @ sub_w @ np.diag(sub_d_inv)
            sub_l = (sub_l + sub_l.T) / 2.0
            sub_vals, sub_vecs = np.linalg.eigh(sub_l)
            take_local = min(dim, size - 1)
            local_embed[:, :take_local] = sub_vecs[:, 1:1 + take_local]
            local_eigvals[comp] = sub_vals
        else:
            local_eigvals[comp] = np.array([0.0])
        local_embeddings[comp] = local_embed

    return GraphData(
        sample_ids=sample_ids, coords=coords, edges=edges, weight_scale_m=scale,
        w_matrix=w_matrix, degree=degree, unweighted_degree=unweighted_degree,
        components=component_labels,
        component_members=component_members, laplacian_sym=laplacian_sym,
        eigvals=eigvals, eigvecs=eigvecs, embed_spec=embed_spec,
        embed_nontrivial=embed_nontrivial, local_embeddings=local_embeddings,
        local_eigvals=local_eigvals,
    )


def geometry_audit(graph: GraphData, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """坐标几何邻接审计：找出距离很近但台账未登记的点对（邻接漏登线索）。"""
    radius = float(cfg["graph"].get("geom_audit_radius_m", 140.0))
    registered_pairs = {
        tuple(sorted((edge.sample_id_a, edge.sample_id_b))) for edge in graph.edges
    }
    rows: list[dict[str, Any]] = []
    n = len(graph.sample_ids)
    for i in range(n):
        for j in range(i + 1, n):
            distance = float(np.hypot(graph.coords[i, 0] - graph.coords[j, 0],
                                     graph.coords[i, 1] - graph.coords[j, 1]))
            pair = tuple(sorted((graph.sample_ids[i], graph.sample_ids[j])))
            if distance <= radius and pair not in registered_pairs:
                rows.append({
                    "sample_id_a": graph.sample_ids[i],
                    "sample_id_b": graph.sample_ids[j],
                    "distance_m": round(distance, 3),
                    "within_radius_m": radius,
                    "registered_in_ledger": False,
                    "suggestion": "几何距离小于审计半径但邻接表未登记，建议补登或补采核实",
                })
    rows.sort(key=lambda row: row["distance_m"])
    return rows


def detect_chain_path(graph: GraphData, min_size: int = 6) -> dict[str, Any] | None:
    """在图中识别简单长路径分量（连续土链的图结构特征）。

    判定：分量规模 >= min_size，所有节点图度 <= 2，且恰有两个度为 1 的端点。
    返回按路径顺序排列的采样点与边。
    """
    for comp, members in enumerate(graph.component_members):
        member_set = set(members)
        adjacency: dict[int, list[tuple[int, str]]] = {i: [] for i in members}
        for edge in graph.edges:
            ia = graph.sample_ids.index(edge.sample_id_a)
            ib = graph.sample_ids.index(edge.sample_id_b)
            if ia in member_set and ib in member_set:
                adjacency[ia].append((ib, edge.edge_id))
                adjacency[ib].append((ia, edge.edge_id))
        degrees = {i: len(adjacency[i]) for i in members}
        if len(members) < min_size:
            continue
        if any(degrees[i] > 2 for i in members):
            continue
        endpoints = [i for i in members if degrees[i] == 1]
        if len(endpoints) != 2:
            continue
        ordered: list[int] = []
        ordered_edges: list[str] = []
        current = endpoints[0]
        previous = -1
        while True:
            ordered.append(current)
            choices = [(j, eid) for j, eid in adjacency[current] if j != previous]
            if not choices:
                break
            nxt, edge_id = choices[0]
            ordered_edges.append(edge_id)
            previous, current = current, nxt
            if len(ordered) > len(members) + 1:
                break
        if len(ordered) != len(members):
            continue
        return {
            "component_id": comp,
            "ordered_indices": ordered,
            "ordered_sample_ids": [graph.sample_ids[i] for i in ordered],
            "ordered_edge_ids": ordered_edges,
        }
    return None
