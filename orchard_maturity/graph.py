"""K 近邻对称邻接图与带重启的类概率传播。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy.sparse import csr_matrix, diags
from sklearn.preprocessing import StandardScaler

from .errors import EmptyAdjacencyGraphError


@dataclass
class GraphData:
    weights: csr_matrix
    transition: csr_matrix
    sigma: float
    k_effective: int
    directed_edge_count: int
    undirected_edge_count: int
    feature_scaler_mean: list[float]
    feature_scaler_scale: list[float]


@dataclass
class PropagationResult:
    probabilities: np.ndarray
    residuals: list[dict[str, Any]]
    iterations_run: int
    converged: bool
    convergence_round: int | None
    tol: float
    max_iter: int
    restart_alpha: float
    unconverged_chunk_ids: list[str]
    chunk_last_change: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))

    @property
    def expected_class_index(self) -> np.ndarray:
        """传播概率的期望成熟度序号（用于与连续成熟度潜变量核对排序）。"""
        classes = np.arange(self.probabilities.shape[1], dtype=float)
        return self.probabilities @ classes

    @property
    def top1(self) -> np.ndarray:
        return np.argmax(self.probabilities, axis=1)

    @property
    def confidence_margin(self) -> np.ndarray:
        """最大类概率减次大类概率。"""
        sorted_p = np.sort(self.probabilities, axis=1)[:, ::-1]
        return sorted_p[:, 0] - sorted_p[:, 1]


def build_symmetric_knn_graph(
    features: np.ndarray,
    chunk_ids: list[str],
    graph_cfg: dict[str, Any],
) -> GraphData:
    """标准化特征后构建高斯核 KNN 图，并按 union 规则对称化。"""
    n = int(features.shape[0])
    if n == 0:
        raise EmptyAdjacencyGraphError(
            "邻接图为空：预处理后没有任何分块（n=0），无法构建 KNN 邻接图",
            details={"config_key": "graph.knn_k", "n_chunks": 0, "chunk_ids": []},
        )

    k_requested = int(graph_cfg["knn_k"])
    k_effective = min(k_requested, n - 1)
    if k_effective < 1:
        raise EmptyAdjacencyGraphError(
            f"邻接图为空：分块数 n={n}，KNN 邻居数 k={k_requested} 无法满足 k < n",
            details={"config_key": "graph.knn_k", "value": k_requested, "n_chunks": n,
                     "chunk_ids": chunk_ids[:20]},
        )

    scaler = StandardScaler()
    scaled = scaler.fit_transform(features)

    diff = scaled[:, None, :] - scaled[None, :, :]
    distances = np.sqrt(np.sum(diff * diff, axis=2))
    np.fill_diagonal(distances, np.inf)

    neighbor_idx = np.argpartition(distances, k_effective - 1, axis=1)[:, :k_effective]
    row_index = np.arange(n)[:, None]
    neighbor_dist = distances[row_index, neighbor_idx]
    kth_distance = np.max(neighbor_dist, axis=1)
    positive_kth = kth_distance[kth_distance > 0]
    sigma = float(np.median(positive_kth)) if positive_kth.size else 1.0
    if not math.isfinite(sigma) or sigma <= 0:
        sigma = 1.0
    sigma *= float(graph_cfg.get("sigma_scale", 1.0))

    rows: list[int] = []
    cols: list[int] = []
    weights: list[float] = []
    for i in range(n):
        for local in range(k_effective):
            j = int(neighbor_idx[i, local])
            d = float(neighbor_dist[i, local])
            weight = math.exp(-(d * d) / (2.0 * sigma * sigma))
            rows.append(i)
            cols.append(j)
            weights.append(weight)

    directed = csr_matrix(
        (np.asarray(weights, dtype=float), (np.asarray(rows), np.asarray(cols))),
        shape=(n, n),
    )
    symmetrize = graph_cfg.get("symmetrize", "union")
    if symmetrize == "intersection":
        mask = (directed > 0).multiply(directed.T > 0)
        weights_sym = directed.multiply(mask)
        weights_sym = weights_sym.maximum(weights_sym.T)
    else:
        weights_sym = directed.maximum(directed.T)
    weights_sym = weights_sym.tocsr()
    weights_sym.setdiag(0.0)
    weights_sym.eliminate_zeros()

    if weights_sym.nnz == 0:
        raise EmptyAdjacencyGraphError(
            "邻接图为空：KNN 对称化后没有任何边",
            details={"config_key": "graph.knn_k", "n_chunks": n, "k_effective": k_effective,
                     "chunk_ids": chunk_ids[:20]},
        )

    degree = np.asarray(weights_sym.sum(axis=1)).ravel()
    isolated = np.where(degree <= 0)[0]
    if isolated.size:
        degree[isolated] = 1.0
    transition = diags(1.0 / degree) @ weights_sym
    transition = transition.tocsr()

    undirected_edges = int(weights_sym.nnz // 2)
    return GraphData(
        weights=weights_sym,
        transition=transition,
        sigma=sigma,
        k_effective=k_effective,
        directed_edge_count=int(directed.nnz),
        undirected_edge_count=undirected_edges,
        feature_scaler_mean=[float(v) for v in scaler.mean_],
        feature_scaler_scale=[float(v) for v in scaler.scale_],
    )


def _row_normalize(matrix: np.ndarray) -> np.ndarray:
    totals = matrix.sum(axis=1, keepdims=True)
    normalized = np.zeros_like(matrix, dtype=float)
    nonzero = totals.ravel() > 0
    normalized[nonzero] = matrix[nonzero] / totals[nonzero]
    return normalized


def restarted_propagation(
    seed_indices: np.ndarray,
    seed_labels: np.ndarray,
    n_classes: int,
    chunk_ids: list[str],
    graph: GraphData,
    prop_cfg: dict[str, Any],
) -> PropagationResult:
    """带重启（Personalized-PageRank 式）的类概率传播。

    迭代式::

        F^{t+1} = alpha * Y + (1 - alpha) * P @ F^t

    其中 ``Y`` 仅在人工种子分块上为 one-hot，``P`` 为行随机转移矩阵；
    每轮对行归一化得到类概率，并以相邻两轮概率向量的最大绝对变化作为残差。
    """
    tol = float(prop_cfg["tol"])
    max_iter = int(prop_cfg["max_iter"])
    alpha = float(prop_cfg["restart_alpha"])
    n = len(chunk_ids)

    source = np.zeros((n, n_classes), dtype=float)
    seed_indices = np.asarray(seed_indices, dtype=int)
    source[seed_indices, seed_labels.astype(int)] = 1.0

    raw_scores = source.copy()
    probabilities = _row_normalize(raw_scores)
    residuals: list[dict[str, Any]] = []
    converged = False
    convergence_round: int | None = None
    last_chunk_change = np.zeros(n, dtype=float)

    for iteration in range(1, max_iter + 1):
        propagated = graph.transition @ raw_scores
        if hasattr(propagated, "toarray"):
            propagated = propagated.toarray()
        raw_next = alpha * source + (1.0 - alpha) * np.asarray(propagated)
        next_probabilities = _row_normalize(raw_next)
        change = np.max(np.abs(next_probabilities - probabilities), axis=1)
        residual = float(np.max(change))
        residuals.append({
            "iteration": iteration,
            "max_abs_change": residual,
            "mean_abs_change": float(np.mean(change)),
        })
        raw_scores = raw_next
        probabilities = next_probabilities
        last_chunk_change = change
        if residual < tol:
            converged = True
            convergence_round = iteration
            break

    unconverged_ids: list[str] = []
    if not converged:
        unconverged_mask = last_chunk_change > tol
        unconverged_ids = [chunk_ids[i] for i in np.where(unconverged_mask)[0]]

    return PropagationResult(
        probabilities=probabilities,
        residuals=residuals,
        iterations_run=len(residuals),
        converged=converged,
        convergence_round=convergence_round,
        tol=tol,
        max_iter=max_iter,
        restart_alpha=alpha,
        unconverged_chunk_ids=unconverged_ids,
        chunk_last_change=last_chunk_change,
    )
