"""不共享解析路径的数值微分参考。

本模块用独立的标量表达式重写整条复合激活（不导入 activation.py 的任何
函数/缓存），再对每个输入元素做中心差分。目标标量与解析反向一致：
``L = score.sum()``，因此反向的上游梯度全为 1。
"""

from __future__ import annotations

import numpy as np

from .activation import LN_EPS, THRESHOLD


def _scalar_score_sum(
    features: dict[str, np.ndarray],
    scale: np.ndarray,
    bias: np.ndarray,
    thr: float,
) -> float:
    """独立实现：显式标量公式，逐输入平均后整体求和。"""
    names = list(features)
    total = 0.0
    for name in names:
        x = features[name]
        u = np.add(np.multiply(x, scale), bias)
        mu = u.mean(axis=-1, keepdims=True)
        centered = u - mu
        variance = (centered * centered).mean(axis=-1, keepdims=True)
        denom = np.sqrt(variance + LN_EPS)
        z = centered / denom
        shrink = np.abs(z) - thr
        positive = np.maximum(shrink, 0.0)
        soft_thr = np.sign(z) * positive
        # 数值稳定的 softplus：max(t,0) + log(1+exp(-|t|))
        stable = np.maximum(soft_thr, 0.0) + np.log(
            1.0 + np.exp(-np.abs(soft_thr))
        )
        total += stable.sum()
    return total / len(names)


def numeric_gradient(
    features: dict[str, np.ndarray],
    scale: np.ndarray,
    bias: np.ndarray,
    thr: float = THRESHOLD,
    h: float = 1e-6,
) -> dict[str, np.ndarray]:
    """对每个输入元素中心差分，返回各输入原始形状的数值梯度。"""
    base = {
        "features": {k: v.copy() for k, v in features.items()},
        "scale": scale.copy(),
        "bias": bias.copy(),
    }

    def loss_with(kind: str, key: str | None, arr: np.ndarray) -> float:
        if kind == "features":
            feats = dict(base["features"])
            feats[key] = arr
            return _scalar_score_sum(feats, base["scale"], base["bias"], thr)
        if kind == "scale":
            return _scalar_score_sum(base["features"], arr, base["bias"], thr)
        return _scalar_score_sum(base["features"], base["scale"], arr, thr)

    grads: dict[str, np.ndarray] = {}
    for key, arr in base["features"].items():
        g = np.zeros_like(arr, dtype=np.float64)
        flat = arr.copy()
        for idx in np.ndindex(*arr.shape):
            bumped = flat.copy()
            bumped[idx] += h
            up = loss_with("features", key, bumped)
            bumped = flat.copy()
            bumped[idx] -= h
            down = loss_with("features", key, bumped)
            g[idx] = (up - down) / (2.0 * h)
        grads[f"feature:{key}"] = g

    for kind, arr in (("scale", base["scale"]), ("bias", base["bias"])):
        g = np.zeros_like(arr, dtype=np.float64)
        flat = arr.copy()
        for idx in np.ndindex(*arr.shape):
            bumped = flat.copy()
            bumped[idx] += h
            up = loss_with(kind, None, bumped)
            bumped = flat.copy()
            bumped[idx] -= h
            down = loss_with(kind, None, bumped)
            g[idx] = (up - down) / (2.0 * h)
        grads[kind] = g
    return grads


def compare_gradients(
    analytic: dict[str, np.ndarray],
    numeric: dict[str, np.ndarray],
    broadcast_inputs: set[str],
) -> dict:
    """逐元素比对，按绝对误差降序输出差异清单并标注环节。"""
    records = []
    max_error = -1.0
    max_record = None
    for key in analytic:
        a = np.asarray(analytic[key], dtype=np.float64)
        n = np.asarray(numeric[key], dtype=np.float64)
        if a.shape != n.shape:
            raise ValueError(f"{key} 梯度形状不一致: {a.shape} vs {n.shape}")
        stage = (
            "broadcast_reduction"
            if key in broadcast_inputs
            else "activation_derivative"
        )
        diff = np.abs(a - n)
        for idx in np.ndindex(*a.shape):
            err = float(diff[idx])
            record = {
                "input": key,
                "index": list(idx),
                "analytic": float(a[idx]),
                "numeric": float(n[idx]),
                "abs_error": err,
                "stage": stage,
            }
            records.append(record)
            if err > max_error:
                max_error = err
                max_record = record
    records.sort(key=lambda r: r["abs_error"], reverse=True)
    return {
        "records": records,
        "max_error": max_error if max_record else 0.0,
        "max_error_location": max_record,
        "element_count": len(records),
    }
