"""Independent per-vertex reference implementation for acceptance cross-checks.

This module is deliberately written in a plain imperative style (explicit
per-window / per-vertex / per-column loops, ``math.floor`` style bracketing and
explicit scatter accumulation).  It does **not** import the vectorized
pooling / upsample / gradients modules, so agreeing outputs between
:mod:`dentalpool.engine` and this reference is a genuine independent check of
max/avg pooling, boundary attribution and gradient allocation.
"""

import math
from typing import Any, Dict, List, Optional, Sequence

import numpy as np


def reference_windows(n_vertices: int, window_size: int, stride: int) -> List[Dict[str, Any]]:
    windows: List[Dict[str, Any]] = []
    kid = 0
    start = 0
    while start < n_vertices:
        end = min(n_vertices, start + window_size)
        windows.append(
            {"kid": kid, "start": start, "end": end,
             "indices": list(range(start, end))}
        )
        kid += 1
        if end >= n_vertices:
            break
        start += stride
    return windows


def reference_coordinates(
    windows: Sequence[Dict[str, Any]], n_vertices: int, mode: str, stride: int
) -> tuple[List[float], List[float]]:
    k_count = len(windows)
    if mode == "start_grid":
        step = windows[1]["start"] - windows[0]["start"] if k_count >= 2 else stride
        query = [i / float(step) for i in range(n_vertices)]
        nodes = [float(k) for k in range(k_count)]
    elif mode == "window_center":
        query = [float(i) for i in range(n_vertices)]
        nodes = [float((w["start"] + w["end"] - 1) / 2.0) for w in windows]
    else:
        raise ValueError(mode)
    return query, nodes


def reference_weights(
    query: Sequence[float], nodes: Sequence[float], clamp_edges: bool = True
) -> Dict[str, List[Any]]:
    k_count = len(nodes)
    idx_low: List[int] = []
    idx_high: List[int] = []
    w_low: List[float] = []
    w_high: List[float] = []
    clamped: List[int] = []
    for i, raw_t in enumerate(query):
        t = float(raw_t)
        if clamp_edges:
            tc = min(max(t, nodes[0]), nodes[-1])
            if t < nodes[0] or t > nodes[-1]:
                clamped.append(i)
        else:
            tc = t
        hi = k_count - 1
        for j in range(1, k_count):
            if nodes[j] >= tc:
                hi = j
                break
        lo = hi - 1
        span = nodes[hi] - nodes[lo]
        wh = 0.0 if span == 0 else (tc - nodes[lo]) / span
        wh = min(1.0, max(0.0, wh))
        wl = 1.0 - wh
        idx_low.append(lo)
        idx_high.append(hi)
        w_low.append(wl)
        w_high.append(wh)
    return {
        "idx_low": idx_low, "idx_high": idx_high,
        "weight_low": w_low, "weight_high": w_high,
        "clamped_vertices": clamped,
    }


def reference_max_pool(features: np.ndarray, windows: Sequence[Dict[str, Any]]):
    n_vertices, d_dim = features.shape
    k_count = len(windows)
    values = np.zeros((k_count, d_dim), dtype=np.float64)
    response = np.zeros((k_count, d_dim), dtype=np.int64)
    for k, win in enumerate(windows):
        for d in range(d_dim):
            best_value = -math.inf
            best_vertex = None
            for v in win["indices"]:  # ascending vertex order
                value = float(features[v, d])
                if value > best_value:  # strict: first (smallest id) wins ties
                    best_value = value
                    best_vertex = v
            values[k, d] = best_value
            response[k, d] = best_vertex
    return values, response


def reference_avg_pool(features: np.ndarray, windows: Sequence[Dict[str, Any]]):
    _, d_dim = features.shape
    k_count = len(windows)
    values = np.zeros((k_count, d_dim), dtype=np.float64)
    weights: List[List[float]] = []
    for k, win in enumerate(windows):
        members = win["indices"]
        m = len(members)
        win_weights = [1.0 / m for _ in members]
        weights.append(win_weights)
        for d in range(d_dim):
            total = 0.0
            for v in members:
                total += float(features[v, d])
            values[k, d] = total / m
    return values, weights


def reference_attribution(
    n_vertices: int,
    windows: Sequence[Dict[str, Any]],
    response: Optional[np.ndarray],
    avg_weights: Optional[Sequence[Sequence[float]]],
    pool_types: Sequence[str],
    priority: Sequence[str] = ("max", "avg"),
) -> Dict[str, Any]:
    coverage: List[List[int]] = [[] for _ in range(n_vertices)]
    for win in windows:
        for v in win["indices"]:
            coverage[v].append(win["kid"])

    rank = {pt: i for i, pt in enumerate(priority)}
    attributed: Dict[int, int] = {}
    decisions: Dict[int, str] = {}
    for v in range(n_vertices):
        candidates = []
        for kid in coverage[v]:
            start = windows[kid]["start"]
            for pt in pool_types:
                candidates.append((start, rank.get(pt, len(priority)), kid, pt))
        if not candidates:
            attributed[v] = -1
            decisions[v] = "no_coverage"
            continue
        best = min(candidates)
        attributed[v] = best[2]
        starts = [windows[k]["start"] for k in coverage[v]]
        if len(starts) != len(set(starts)):
            decisions[v] = "same_start_pool_type"
        elif len(coverage[v]) == 1:
            decisions[v] = "single_coverage"
        else:
            decisions[v] = "earliest_start"

    max_map: Dict[int, Dict[int, List[int]]] = {v: {} for v in range(n_vertices)}
    if response is not None:
        for k in range(response.shape[0]):
            for d in range(response.shape[1]):
                v = int(response[k, d])
                max_map[v].setdefault(k, []).append(d)

    avg_map: Dict[int, Dict[int, float]] = {v: {} for v in range(n_vertices)}
    if avg_weights is not None:
        for k, win in enumerate(windows):
            for local, v in enumerate(win["indices"]):
                avg_map[v][k] = avg_weights[k][local]

    overlap = [v for v in range(n_vertices) if len(coverage[v]) >= 2]
    uncovered = [v for v in range(n_vertices) if len(coverage[v]) == 0]
    diff_list = []
    for v in overlap:
        max_windows = sorted(max_map[v].keys())
        conflict = any(k != attributed[v] for k in max_windows)
        diff_list.append(
            {
                "vertex": v,
                "covered_windows": list(coverage[v]),
                "coverage_count": len(coverage[v]),
                "unified_attributed_window": attributed[v],
                "rule_decision": decisions[v],
                "max_response_windows": max_windows,
                "max_conflicts_with_rule": conflict,
                "avg_member_windows": sorted(avg_map[v].keys()),
            }
        )
    return {
        "coverage": coverage,
        "attributed_window": attributed,
        "decision": decisions,
        "overlap_vertices": overlap,
        "uncovered": uncovered,
        "diff_list": diff_list,
        "max_map": max_map,
        "avg_map": avg_map,
    }


def reference_upsample(
    pooled: np.ndarray, plan: Dict[str, List[Any]]
) -> np.ndarray:
    n_vertices = len(plan["idx_low"])
    d_dim = pooled.shape[1]
    out = np.zeros((n_vertices, d_dim), dtype=np.float64)
    for i in range(n_vertices):
        lo, hi = plan["idx_low"][i], plan["idx_high"][i]
        wl, wh = plan["weight_low"][i], plan["weight_high"][i]
        for d in range(d_dim):
            out[i, d] = wl * pooled[lo, d] + wh * pooled[hi, d]
    return out


def reference_upsample_backward(
    grad_up: np.ndarray, plan: Dict[str, List[Any]], k_count: int
) -> np.ndarray:
    n_vertices, d_dim = grad_up.shape
    grad_pooled = np.zeros((k_count, d_dim), dtype=np.float64)
    for i in range(n_vertices):
        lo, hi = plan["idx_low"][i], plan["idx_high"][i]
        wl, wh = plan["weight_low"][i], plan["weight_high"][i]
        for d in range(d_dim):
            grad_pooled[lo, d] += grad_up[i, d] * wl
            grad_pooled[hi, d] += grad_up[i, d] * wh
    return grad_pooled


def reference_gradients(
    grad_pooled: np.ndarray,
    pool_type: str,
    windows: Sequence[Dict[str, Any]],
    response: Optional[np.ndarray],
    avg_weights: Optional[Sequence[Sequence[float]]],
    n_vertices: int,
) -> tuple[np.ndarray, List[float]]:
    """Explicit scatter allocation; returns ``(gF (N,D), window_sums K)``."""
    k_count, d_dim = grad_pooled.shape
    grad_vertices = np.zeros((n_vertices, d_dim), dtype=np.float64)
    window_sums = [0.0 for _ in range(k_count)]
    for k, win in enumerate(windows):
        if pool_type == "max":
            for d in range(d_dim):
                v = int(response[k, d])
                grad_vertices[v, d] += float(grad_pooled[k, d])
                window_sums[k] += float(grad_pooled[k, d])
        else:
            weights = avg_weights[k]
            for local, v in enumerate(win["indices"]):
                w = weights[local]
                for d in range(d_dim):
                    amount = float(grad_pooled[k, d]) * w
                    grad_vertices[v, d] += amount
                    window_sums[k] += amount
    return grad_vertices, window_sums


def reference_pipeline(
    features: np.ndarray,
    window_size: int,
    stride: int,
    pool_types: Sequence[str] = ("max", "avg"),
    coordinate_mode: str = "start_grid",
    clamp_edges: bool = True,
    upstream_grad: Optional[np.ndarray] = None,
    priority: Sequence[str] = ("max", "avg"),
) -> Dict[str, Any]:
    """Run the whole spec with naive per-vertex loops."""
    features = np.asarray(features, dtype=np.float64)
    n_vertices, d_dim = features.shape
    windows = reference_windows(n_vertices, window_size, stride)
    query, nodes = reference_coordinates(windows, n_vertices, coordinate_mode, stride)
    plan = reference_weights(query, nodes, clamp_edges)

    max_values, max_response = reference_max_pool(features, windows)
    avg_values, avg_weights = reference_avg_pool(features, windows)
    attribution = reference_attribution(
        n_vertices, windows, max_response, avg_weights, pool_types, priority
    )

    result: Dict[str, Any] = {
        "windows": windows,
        "query_coords": query,
        "node_coords": nodes,
        "plan": plan,
        "max_values": max_values,
        "max_response": max_response,
        "avg_values": avg_values,
        "avg_weights": avg_weights,
        "attribution": attribution,
        "upsample": {},
        "grad_pooled": {},
        "grad_vertices": {},
        "window_sums": {},
    }

    if upstream_grad is not None:
        grad_up = np.asarray(upstream_grad, dtype=np.float64)
        g_p = reference_upsample_backward(grad_up, plan, len(windows))
        result["grad_pooled_shared"] = g_p
        for pt in pool_types:
            pooled = max_values if pt == "max" else avg_values
            result["upsample"][pt] = reference_upsample(pooled, plan)
            response = max_response if pt == "max" else None
            weights = avg_weights if pt == "avg" else None
            g_f, sums = reference_gradients(
                g_p, pt, windows, response, weights, n_vertices
            )
            result["grad_pooled"][pt] = g_p
            result["grad_vertices"][pt] = g_f
            result["window_sums"][pt] = sums
    return result
