"""复合激活前向与解析反向。

每个特征输入走同一条复合链路（参数在所有输入间共享）：

1. 逐元素线性缩放：           ``u = x * scale + bias``
2. 沿尾维归一化（含可扩展轴）：``n = (u - mean(u)) / sqrt(var(u) + eps)``
3. 软阈值：                   ``t = sign(n) * max(|n| - thr, 0)``
4. 平滑激活（softplus）：      ``s = log(1 + exp(-|t|)) + max(t, 0)``

多个输入的结果取算术平均得到候选得分，因此输入数量是可变的，
包括零输入（由上层用 ``E_NO_INPUT`` 拦截）。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


LN_EPS = 1e-12
THRESHOLD = 0.5


@dataclass
class LayerCache:
    u: np.ndarray
    n: np.ndarray
    t: np.ndarray
    sigma: np.ndarray
    gn: np.ndarray
    scale_full: np.ndarray
    bias_full: np.ndarray


def _softplus(t: np.ndarray) -> np.ndarray:
    return np.logaddexp(0.0, t)


def _soft_threshold(n: np.ndarray, thr: float) -> np.ndarray:
    return np.sign(n) * np.maximum(np.abs(n) - thr, 0.0)


def _layernorm(u: np.ndarray, axis: int = -1, eps: float = LN_EPS):
    mean = u.mean(axis=axis, keepdims=True)
    var = ((u - mean) ** 2).mean(axis=axis, keepdims=True)
    sigma = np.sqrt(var + eps)
    n = (u - mean) / sigma
    return n, mean, sigma


def forward(
    features: dict[str, np.ndarray],
    scale_full: np.ndarray,
    bias_full: np.ndarray,
    thr: float = THRESHOLD,
) -> dict:
    """对可变数目的特征输入逐元素计算，返回得分与每输入缓存。"""
    names = list(features)
    n_inputs = len(names)
    if n_inputs == 0:
        raise ValueError("复合激活输入数量为零，应由上层 E_NO_INPUT 拦截")

    accum = None
    caches: list[LayerCache] = []
    for name in names:
        x = features[name]
        u = x * scale_full + bias_full
        n, _mean, sigma = _layernorm(u)
        t = _soft_threshold(n, thr)
        s = _softplus(t)
        accum = s if accum is None else accum + s
        caches.append(
            LayerCache(
                u=u,
                n=n,
                t=t,
                sigma=sigma,
                gn=np.empty_like(n),
                scale_full=scale_full,
                bias_full=bias_full,
            )
        )
    score = accum / n_inputs
    return {
        "score": score,
        "caches": caches,
        "names": names,
        "n_inputs": n_inputs,
    }


def _layernorm_backward(gn: np.ndarray, n: np.ndarray, sigma: np.ndarray):
    """沿尾维归一化的反向，仅依赖归一化结果与 sigma。"""
    mean_gn = gn.mean(axis=-1, keepdims=True)
    mean_gn_n = (gn * n).mean(axis=-1, keepdims=True)
    return (gn - mean_gn - n * mean_gn_n) / sigma


def backward(
    features: dict[str, np.ndarray],
    forward_out: dict,
    thr: float = THRESHOLD,
) -> dict:
    """以输出求和为标量损失，返回全输出形状梯度与各输入梯度。"""
    caches: list[LayerCache] = forward_out["caches"]
    names = forward_out["names"]
    n_inputs = forward_out["n_inputs"]

    grad_features: dict[str, np.ndarray] = {}
    grad_scale_full = np.zeros_like(caches[0].scale_full, dtype=np.float64)
    grad_bias_full = np.zeros_like(caches[0].bias_full, dtype=np.float64)

    # d(score)/d(s_k) = 1/N；score = mean_k s_k。
    gs = np.full_like(forward_out["score"], 1.0 / n_inputs, dtype=np.float64)

    for name, cache in zip(names, caches):
        # softplus 导数：1 / (1 + exp(-t)) = sigmoid(t)
        gt = gs * (1.0 / (1.0 + np.exp(-cache.t)))
        # 软阈值导数：|n| > thr 处为 1，其余（含折点）按 0
        dn = gt * (np.abs(cache.n) > thr)
        du = _layernorm_backward(dn, cache.n, cache.sigma)
        grad_scale_full += du * features[name]
        grad_bias_full += du
        grad_features[name] = du * cache.scale_full

    return {
        "features": grad_features,
        "scale_full": grad_scale_full,
        "bias_full": grad_bias_full,
    }
