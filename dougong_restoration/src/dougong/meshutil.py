"""网格通用工具：单位化、面法线、边-三角形邻接表。"""
from __future__ import annotations

from collections import defaultdict

import numpy as np


def normalize_rows(x: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    norms = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.maximum(norms, eps)


def face_normals(V: np.ndarray, F: np.ndarray) -> np.ndarray:
    """返回每个三角形的几何法线（未单位化的叉积，模长为 2 倍面积）。"""
    p0 = V[F[:, 0]]
    p1 = V[F[:, 1]]
    p2 = V[F[:, 2]]
    return np.cross(p1 - p0, p2 - p0)


def face_areas(V: np.ndarray, F: np.ndarray) -> np.ndarray:
    return 0.5 * np.linalg.norm(face_normals(V, F), axis=1)


def edge_key(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def build_edge_map(F: np.ndarray) -> dict[tuple[int, int], list[int]]:
    """无向边 -> 相邻三角形编号列表（局部索引）。"""
    edge_to_tris: dict[tuple[int, int], list[int]] = defaultdict(list)
    for ti, (a, b, c) in enumerate(F):
        for e in ((a, b), (b, c), (c, a)):
            edge_to_tris[edge_key(int(e[0]), int(e[1]))].append(ti)
    return dict(edge_to_tris)


def tris_touching_vertices(F: np.ndarray, vert_ids: list[int] | np.ndarray) -> set[int]:
    """返回与给定顶点集合相接的全部三角形编号。"""
    wanted = set(int(v) for v in vert_ids)
    out: set[int] = set()
    for ti, tri in enumerate(F):
        if any(int(v) in wanted for v in tri):
            out.add(ti)
    return out
