"""轻量 DTW / 子序列 DTW（NumPy 实现，用于变体模板匹配与边界精修）。"""
from __future__ import annotations

import numpy as np

INF = 1e18


def _frame_dist(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    # a: (U,D), b: (V,D) -> (U,V) 均方欧氏代价
    a2 = (a * a).sum(axis=1)[:, None]
    b2 = (b * b).sum(axis=1)[None, :]
    return np.maximum(a2 + b2 - 2.0 * a @ b.T, 0.0) / max(a.shape[1], 1)


def subsequence_dtw(template: np.ndarray, observed: np.ndarray) -> dict:
    """允许模板对齐到 observed 的任意连续子段。

    返回 best 归一化代价、observed 起止帧（含端点）与对齐路径。
    """
    u = len(template)
    v = len(observed)
    if u == 0 or v == 0:
        return {"cost": INF, "obs_start": 0, "obs_end": max(v - 1, 0), "path": []}
    dist = _frame_dist(template, observed)
    dp = np.full((u, v), INF, dtype=np.float64)
    back = np.full((u, v), -1, dtype=np.int8)  # 0=up(i-1,j),1=left(i,j-1),2=diag
    dp[0, :] = dist[0, :]
    for i in range(1, u):
        drow = dist[i]
        prev = dp[i - 1]
        cur = dp[i]
        cur[0] = drow[0] + prev[0]
        back[i, 0] = 0
        for j in range(1, v):
            costs = (prev[j], cur[j - 1], prev[j - 1])
            k = int(np.argmin(costs))
            cur[j] = drow[j] + costs[k]
            back[i, j] = k
    j_end = int(np.argmin(dp[u - 1, :]))
    total = dp[u - 1, j_end]
    path = []
    i, j = u - 1, j_end
    while i >= 0 and j >= 0:
        path.append((i, j))
        if i == 0:
            break
        step = back[i, j]
        if step == 0:
            i -= 1
        elif step == 1:
            j -= 1
        else:
            i -= 1
            j -= 1
    j_start = min(p[1] for p in path)
    path_len = max(len(path), 1)
    return {"cost": float(total / path_len), "obs_start": j_start,
            "obs_end": j_end, "path": path}


def full_dtw_cost(a: np.ndarray, b: np.ndarray) -> float:
    """两端固定的标准 DTW 归一化代价（内容一致性检查用）。"""
    u, v = len(a), len(b)
    if u == 0 or v == 0:
        return INF
    dist = _frame_dist(a, b)
    dp = np.full((u, v), INF, dtype=np.float64)
    dp[0, 0] = dist[0, 0]
    for i in range(u):
        for j in range(v):
            if i == 0 and j == 0:
                continue
            best = INF
            if i > 0:
                best = min(best, dp[i - 1, j])
            if j > 0:
                best = min(best, dp[i, j - 1])
            if i > 0 and j > 0:
                best = min(best, dp[i - 1, j - 1])
            dp[i, j] = dist[i, j] + best
    # 路径长度近似 u+v
    return float(dp[u - 1, v - 1] / max(u + v, 1))
