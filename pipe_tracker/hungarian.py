"""匈牙利算法（最小权完美/部分指派）的纯 NumPy 实现。

只依赖 NumPy，用于：
1. 逐帧候选与已有轨迹的一对一关联；
2. 遮挡恢复阶段待定轨迹与重现候选的全局一对一重连分配。

实现采用经典 O(n^3) 增广路算法（cp-algorithms 版本），支持行数 ``n``
不大于列数 ``m`` 的矩形代价矩阵；调用方在行列不等时负责补 dummy 行列。
"""

from __future__ import annotations

import numpy as np

#: 表示“不可指派”的大代价。真实代价均在 [0, 2] 量级。
BIG_COST = 1.0e6


def hungarian_assignment(cost: np.ndarray) -> list[int]:
    """求最小代价指派。

    参数
    ----
    cost:
        形状 ``(n_rows, n_cols)`` 的代价矩阵。若 ``n_rows > n_cols``，
        内部转置求解并把结果还原为“每行 -> 列”的映射。

    返回
    ----
    list[int]
        长度为 ``n_rows`` 的列表，``assign[r]`` 为第 ``r`` 行被指派的列；
        当矩阵需要补 dummy 时调用方自行判断列是否为真实列。
    """
    matrix = np.asarray(cost, dtype=float)
    if matrix.ndim != 2 or matrix.size == 0:
        raise ValueError("hungarian_assignment 需要非空二维代价矩阵")

    rows, cols = matrix.shape
    transposed = False
    if rows > cols:
        matrix = matrix.T
        rows, cols = cols, rows
        transposed = True

    n, m = rows, cols  # 算法要求 n <= m
    inf = float("inf")
    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)      # p[j]：当前与列 j 匹配的行
    way = [0] * (m + 1)   # way[j]：增广路上的前驱列

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = inf
            j1 = 0
            row_cost = matrix[i0 - 1]
            for j in range(1, m + 1):
                if not used[j]:
                    cur = float(row_cost[j - 1]) - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    # p[j] 是分配给列 j 的行（1-based）；转为 行 -> 列
    row_to_col = [-1] * n
    for j in range(1, m + 1):
        if p[j] != 0:
            row_to_col[p[j] - 1] = j - 1

    if not transposed:
        return row_to_col

    # 转置求解时：转置后的“行”对应原矩阵的列。
    # row_to_col[k] 是原第 k 列被指派到的原行。
    original_rows, original_cols = cols, rows
    result = [-1] * original_rows
    for original_col in range(original_cols):
        assigned_original_row = row_to_col[original_col]
        if assigned_original_row >= 0:
            result[assigned_original_row] = original_col
    return result


def gated_matrix(valid: np.ndarray, costs: np.ndarray) -> np.ndarray:
    """把布尔有效掩码与真实代价合成匈牙利矩阵，无效位置填 ``BIG_COST``。"""
    matrix = np.where(valid, costs, BIG_COST)
    return matrix.astype(float)


def is_real_assignment(cost_matrix: np.ndarray, row: int, col: int) -> bool:
    """判断匈牙利指派是否落在真实（非 dummy/非禁配）位置。"""
    if col < 0 or col >= cost_matrix.shape[1]:
        return False
    return float(cost_matrix[row, col]) < BIG_COST / 2.0
