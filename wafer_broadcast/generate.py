"""固定种子合成晶圆候选特征与参数描述。

只产出 JSON 描述（形状 + 随机数生成元信息 + 异常注入标记），
由 :func:`wafer_broadcast.loader.materialize` 在内存中重建张量，
不依赖任何外部数据集或服务。
"""

from __future__ import annotations

import json
import os

SEED = 20261208


def _rng(seed: int):
    import numpy as np

    return np.random.default_rng(seed)


def build_descriptors() -> list[dict]:
    """构造可广播正常样本与四类异常注入样本。"""
    samples = [
        {
            "id": "S1_broadcast_ok",
            "feature_shape": [3, 2, 4, 5],
            "n_features": 2,
            "scale_shape": [4, 5],
            "bias_shape": [2, 1, 5],
            "inject": None,
        },
        {
            "id": "S2_expand_axis_ok",
            "feature_shape": [2, 3, 3, 4],
            "n_features": 3,
            "scale_shape": [1, 3, 4],
            "bias_shape": [1, 1, 1, 4],
            "inject": None,
        },
        {
            "id": "S3_inject_mismatch",
            "feature_shape": [3, 2, 4, 5],
            "n_features": 1,
            "scale_shape": [3, 5],
            "bias_shape": [2, 1, 5],
            "inject": "broadcast_mismatch",
        },
        {
            "id": "S4_inject_overflow",
            "feature_shape": [3, 2, 4, 5],
            "n_features": 1,
            "scale_shape": [4, 5],
            "bias_shape": [2, 1, 7],
            "inject": "param_overflow",
        },
        {
            "id": "S5_inject_no_input",
            "feature_shape": [2, 2, 3, 4],
            "n_features": 0,
            "scale_shape": [3, 4],
            "bias_shape": [3, 4],
            "inject": "no_input",
        },
        {
            "id": "S6_inject_neg_stride",
            "feature_shape": [2, 2, 3, 4],
            "n_features": 1,
            "scale_shape": [3, 4],
            "bias_shape": [3, 4],
            "inject": "negative_stride",
        },
    ]
    for index, sample in enumerate(samples):
        sample["seed"] = SEED + index
    return samples


def write_descriptors(path: str) -> str:
    samples = build_descriptors()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"seed": SEED, "samples": samples}, fh, ensure_ascii=False, indent=2)
    return path


if __name__ == "__main__":
    target = os.path.join(os.path.dirname(__file__), "data", "samples.json")
    print("written:", write_descriptors(target))
