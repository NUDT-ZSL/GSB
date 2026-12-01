"""Sliding-window blocks along the vertex order and window-grid coordinates.

Windows are anchored at ``start_k = k * stride`` in vertex-index space and
cover ``[start_k, min(start_k + window_size, N))``.  A block whose actual
count is smaller than ``window_size`` is a tail/clip block: its mean and
weights use the real covered vertex count, never zero padding.

The upsample step treats the K pooled values as nodes of a one-dimensional
window lattice and computes bilinear-kernel weights for every original vertex
from its continuous coordinate on that lattice.  Coordinates outside the node
range are clamped to the outer nodes (boundary clamp).
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence

import numpy as np

from .config import COORD_START_GRID, COORD_WINDOW_CENTER, PoolConfig


@dataclass
class WindowBlock:
    kid: int
    start: int
    end: int  # exclusive
    indices: np.ndarray

    @property
    def count(self) -> int:
        return int(self.indices.shape[0])

    @property
    def is_tail(self) -> bool:
        return self.count < self.window_size

    window_size: int = 0

    def coverage_label(self) -> str:
        return f"v{self.start}..v{self.end - 1}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "window_id": self.kid,
            "start": self.start,
            "end_exclusive": self.end,
            "count": self.count,
            "window_size": self.window_size,
            "is_tail": self.is_tail,
            "coverage_range": self.coverage_label(),
            "vertex_indices": [int(v) for v in self.indices],
        }


def build_windows(n_vertices: int, window_size: int, stride: int) -> List[WindowBlock]:
    """Build all sliding blocks for ``n_vertices`` vertices.

    Starts advance by ``stride`` from 0.  A block is clipped at the sequence
    end and the scan stops once a block reaches the last vertex, so there is
    at most one tail block (the final short block).  When ``stride >=
    window_size`` this still leaves the intended gaps between blocks.
    """
    if window_size < 1 or stride < 1:
        raise ValueError("window_size 与 stride 必须为正整数")
    blocks: List[WindowBlock] = []
    kid = 0
    start = 0
    while start < n_vertices:
        end = min(n_vertices, start + window_size)
        indices = np.arange(start, end, dtype=np.int64)
        blocks.append(
            WindowBlock(
                kid=kid,
                start=int(start),
                end=int(end),
                indices=indices,
                window_size=int(window_size),
            )
        )
        if end >= n_vertices:
            break
        start += stride
        kid += 1
    return blocks


def compute_grid_coordinates(
    blocks: Sequence[WindowBlock],
    n_vertices: int,
    coordinate_mode: str = COORD_START_GRID,
) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(query_coords (N,), node_coords (K,))`` on the window grid.

    * ``start_grid``: node ``k`` sits at grid coordinate ``k`` (window-start
      lattice, spacing ``stride`` vertices); vertex ``i`` has coordinate
      ``i / stride``.
    * ``window_center``: coordinates are in vertex-index units; node ``k``
      sits at the centre of its actual covered span
      ``(start + end - 1) / 2`` and vertex ``i`` sits at ``i``.
    """
    k_count = len(blocks)
    if coordinate_mode == COORD_START_GRID:
        stride = blocks[0].start if len(blocks) > 1 else 0
        # Recover stride from consecutive starts; for a single window the
        # spacing is immaterial because all queries clamp/ bracket node 0.
        if k_count >= 2:
            stride = int(blocks[1].start - blocks[0].start)
        else:
            stride = 1
        query = np.arange(n_vertices, dtype=np.float64) / float(stride)
        nodes = np.arange(k_count, dtype=np.float64)
    elif coordinate_mode == COORD_WINDOW_CENTER:
        query = np.arange(n_vertices, dtype=np.float64)
        nodes = np.array(
            [(b.start + b.end - 1) / 2.0 for b in blocks], dtype=np.float64
        )
    else:
        raise ValueError(f"未知坐标模式：{coordinate_mode!r}")
    return query, nodes


@dataclass
class BilinearWeightPlan:
    """Two-corner (bilinear-kernel) interpolation weights per vertex."""

    query_coords: np.ndarray   # (N,) raw continuous coordinates
    clamped_coords: np.ndarray  # (N,) after edge clamping
    node_coords: np.ndarray   # (K,)
    idx_low: np.ndarray      # (N,) int, lower bracket node
    idx_high: np.ndarray      # (N,) int, upper bracket node
    weight_low: np.ndarray    # (N,)
    weight_high: np.ndarray    # (N,)
    clamped_vertices: np.ndarray  # (M,) vertex indices clamped at an outer edge

    def contributions(self) -> List[List[Dict[str, float]]]:
        """Sparse per-vertex ``[{window, weight}, ...]`` for reports."""
        rows: List[List[Dict[str, float]]] = []
        for i in range(self.query_coords.shape[0]):
            entries: List[Dict[str, float]] = []
            if self.weight_low[i] > 0.0:
                entries.append(
                    {"window_id": int(self.idx_low[i]),
                     "weight": float(self.weight_low[i])}
                )
            if self.weight_high[i] > 0.0:
                entries.append(
                    {"window_id": int(self.idx_high[i]),
                     "weight": float(self.weight_high[i])}
                )
            if not entries:  # pragma: no cover - weights always sum to 1
                entries.append(
                    {"window_id": int(self.idx_low[i]), "weight": 1.0}
                )
            rows.append(entries)
        return rows

    def to_dict(self) -> Dict[str, Any]:
        return {
            "coordinate_mode": None,  # filled by caller for clarity
            "query_coords": [float(x) for x in self.query_coords],
            "clamped_coords": [float(x) for x in self.clamped_coords],
            "node_coords": [float(x) for x in self.node_coords],
            "weights_per_vertex": self.contributions(),
            "clamped_vertex_indices": [int(v) for v in self.clamped_vertices],
        }


def bilinear_window_weights(
    query_coords: np.ndarray,
    node_coords: np.ndarray,
    clamp_edges: bool = True,
) -> BilinearWeightPlan:
    """Compute bilinear-kernel brackets/weights for 1-D window grid nodes.

    The weight formula is the two-corner form of bilinear interpolation along
    the window axis (the feature channel axis is carried independently).
    Out-of-range query coordinates are clamped to the outer node coordinates
    when ``clamp_edges`` is true, giving edge hold semantics.
    """
    query = np.asarray(query_coords, dtype=np.float64).reshape(-1)
    nodes = np.asarray(node_coords, dtype=np.float64).reshape(-1)
    if nodes.size == 0:
        raise ValueError("窗口网格节点数为 0，无法计算插值权重")
    if np.any(np.diff(nodes) <= 0):
        raise ValueError("窗口网格节点坐标必须严格递增")

    raw = query.copy()
    if clamp_edges:
        clamped = np.clip(query, nodes[0], nodes[-1])
    else:
        clamped = query

    outside = (raw < nodes[0]) | (raw > nodes[-1])
    clamped_vertices = np.flatnonzero(outside) if clamp_edges else np.array([], dtype=np.int64)

    if nodes.size == 1:
        ones = np.ones(query.shape[0], dtype=np.float64)
        zeros = np.zeros(query.shape[0], dtype=np.float64)
        zero_idx = np.zeros(query.shape[0], dtype=np.int64)
        return BilinearWeightPlan(
            query_coords=raw,
            clamped_coords=clamped,
            node_coords=nodes,
            idx_low=zero_idx,
            idx_high=zero_idx.copy(),
            weight_low=ones,
            weight_high=zeros,
            clamped_vertices=clamped_vertices.astype(np.int64),
        )

    k_count = nodes.size
    # First node whose coordinate is >= qc; clip into [1, K-1] so that
    # idx_high is always the upper bracket and idx_low = idx_high - 1.
    idx_high = np.searchsorted(nodes, clamped, side="left")
    idx_high = np.clip(idx_high, 1, k_count - 1)
    idx_low = idx_high - 1

    n_low = nodes[idx_low]
    n_high = nodes[idx_high]
    span = n_high - n_low
    safe_span = np.where(span > 0, span, 1.0)
    ratio = (clamped - n_low) / safe_span
    weight_high = np.where(span > 0, ratio, 0.0)
    weight_high = np.clip(weight_high, 0.0, 1.0)
    weight_low = 1.0 - weight_high

    return BilinearWeightPlan(
        query_coords=raw,
        clamped_coords=clamped,
        node_coords=nodes,
        idx_low=idx_low.astype(np.int64),
        idx_high=idx_high.astype(np.int64),
        weight_low=weight_low,
        weight_high=weight_high,
        clamped_vertices=clamped_vertices.astype(np.int64),
    )


def build_weight_plan(blocks: Sequence[WindowBlock], n_vertices: int,
                      config: PoolConfig) -> BilinearWeightPlan:
    query, nodes = compute_grid_coordinates(
        blocks, n_vertices, config.coordinate_mode
    )
    return bilinear_window_weights(query, nodes, clamp_edges=config.clamp_edges)
