"""读取描述并按固定种子物化特征/参数张量。"""

from __future__ import annotations

import json

import numpy as np


def _array(rng: np.random.Generator, shape: list[int]) -> np.ndarray:
    if not shape:
        return np.array(rng.normal(), dtype=np.float64)
    return rng.normal(loc=0.0, scale=0.8, size=tuple(shape)).astype(np.float64)


def materialize(descriptor: dict) -> dict:
    """依据描述重建张量；异常注入在此施加（如负步长翻转）。"""
    rng = np.random.default_rng(descriptor["seed"])
    features = {}
    for k in range(descriptor["n_features"]):
        features[f"x{k}"] = _array(rng, descriptor["feature_shape"])
    scale = _array(rng, descriptor["scale_shape"])
    bias = _array(rng, descriptor["bias_shape"])

    inject = descriptor.get("inject")
    if inject == "negative_stride":
        # 翻转最后一维产生负步长视图，模拟错误的步幅切片。
        scale = scale[..., ::-1]
    return {
        "id": descriptor["id"],
        "features": features,
        "scale": scale,
        "bias": bias,
        "inject": inject,
    }


def load_descriptors(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    return payload["samples"]
