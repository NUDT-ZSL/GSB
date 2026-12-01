"""余弦相似度与向量范数计算（NumPy）。"""

from __future__ import annotations

import numpy as np


def l2_norm(vector: np.ndarray) -> float:
    return float(np.linalg.norm(np.asarray(vector, dtype=np.float64)))


def cosine_similarity_matrix(vectors: np.ndarray) -> np.ndarray:
    """返回 n×n 余弦相似度矩阵。

    零向量的范数为 0，按相似度 0 处理（不产生 NaN），且不会与任何样本成近重复。
    """
    matrix = np.asarray(vectors, dtype=np.float64)
    if matrix.ndim != 2:
        raise ValueError("vectors 必须是二维数组")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    safe_norms = np.where(norms == 0.0, 1.0, norms)
    normalized = matrix / safe_norms
    sim = normalized @ normalized.T
    # 消除浮点误差导致的越界
    np.clip(sim, -1.0, 1.0, out=sim)
    return sim


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    na = l2_norm(a)
    nb = l2_norm(b)
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def centroid(vectors: list[np.ndarray] | np.ndarray) -> np.ndarray:
    return np.mean(np.asarray(vectors, dtype=np.float64), axis=0)
