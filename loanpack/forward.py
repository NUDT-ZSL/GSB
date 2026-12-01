"""确定性微型“前向”：样本固有特征 + 正弦位置编码 + 掩码注意力。

这里不加载真实模型，只用 NumPy 实现一个可复现的小段输出计算，
使“不打包逐样本前向”与“打包后逐段切片前向”可以逐字段比对。
特征只由 (配置种子, 样本稳定序号) 决定，与是否打包无关；位置编码
只依赖段内重置后的位置编号，因此块对角隔离 + 位置归零应当让两条
路径的段输出完全一致（浮点容差内）。
"""
from __future__ import annotations

import numpy as np

from .config import Config
from .samples import Sample


def features_for_sample(sample: Sample, config: Config) -> np.ndarray:
    """生成样本固有的确定性 token 特征，形状 (length, model_dim)。"""
    seed = (int(config.seed) + int(sample.ordinal) * 1_000_003) % (2**63 - 1)
    rng = np.random.default_rng(seed)
    return rng.normal(loc=0.0, scale=1.0, size=(sample.length, config.model_dim)).astype(
        np.float64
    )


def sinusoidal_position_encoding(position_ids: np.ndarray, dim: int) -> np.ndarray:
    """标准正弦位置编码，位置为段内从零开始的编号。"""
    positions = np.asarray(position_ids, dtype=np.float64)
    length = positions.shape[0]
    pe = np.zeros((length, dim), dtype=np.float64)
    if length == 0:
        return pe
    half = dim // 2
    if half > 0:
        div_term = np.exp(
            -np.log(10000.0) * np.arange(half, dtype=np.float64) / max(half - 1, 1)
        )
        angles = positions[:, None] * div_term[None, :]
        pe[:, 0 : 2 * half : 2] = np.sin(angles)
        pe[:, 1 : 2 * half : 2] = np.cos(angles)
    if dim % 2 == 1:
        pe[:, -1] = np.sin(positions * 0.1)
    return pe


def stable_softmax(scores: np.ndarray) -> np.ndarray:
    shifted = scores - scores.max(axis=1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=1, keepdims=True)


def tiny_forward(
    features: np.ndarray,
    position_ids: np.ndarray,
    mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """一次掩码自注意力前向，返回 (逐 token 输出 (L,D), 注意力权重 (L,L))。"""
    if features.shape[0] == 0:
        dim = features.shape[1] if features.ndim == 2 else 0
        return np.zeros((0, dim), dtype=np.float64), np.zeros((0, 0), dtype=np.float64)
    dim = features.shape[1]
    x = features + sinusoidal_position_encoding(position_ids, dim)
    scale = np.sqrt(float(dim))
    scores = (x @ x.T) / scale
    masked_scores = np.where(mask, scores, np.float64(-1e30))
    attention = stable_softmax(masked_scores)
    output = attention @ x
    return output.astype(np.float64), attention
