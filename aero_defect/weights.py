from __future__ import annotations

from pathlib import Path

import numpy as np


def build_weights(seed: int) -> dict[str, np.ndarray]:
    """Create fixed float32 parameters, also consumed by the NumPy reference."""

    rng = np.random.default_rng(seed)

    def conv(out_c: int, in_c: int, k: int) -> np.ndarray:
        scale = np.sqrt(2.0 / (in_c * k * k))
        return rng.normal(0.0, scale, size=(out_c, in_c, k, k)).astype(np.float32)

    def bn(channels: int) -> dict[str, np.ndarray]:
        return {
            "gamma": rng.uniform(0.9, 1.1, size=channels).astype(np.float32),
            "beta": rng.normal(0.0, 0.03, size=channels).astype(np.float32),
            "mean": rng.normal(0.0, 0.08, size=channels).astype(np.float32),
            "var": rng.uniform(0.65, 1.35, size=channels).astype(np.float32),
        }

    bn1 = bn(8)
    bn2 = bn(16)
    weights: dict[str, np.ndarray] = {
        "conv1_w": conv(8, 1, 3),
        "conv1_b": rng.normal(0.0, 0.04, size=8).astype(np.float32),
        "bn1_gamma": bn1["gamma"],
        "bn1_beta": bn1["beta"],
        "bn1_mean": bn1["mean"],
        "bn1_var": bn1["var"],
        "conv2_w": conv(16, 8, 3),
        "conv2_b": rng.normal(0.0, 0.04, size=16).astype(np.float32),
        "bn2_gamma": bn2["gamma"],
        "bn2_beta": bn2["beta"],
        "bn2_mean": bn2["mean"],
        "bn2_var": bn2["var"],
        "fc1_w": rng.normal(0.0, 0.25, size=(16, 16)).astype(np.float32),
        "fc1_b": rng.normal(0.0, 0.04, size=16).astype(np.float32),
        "fc2_w": rng.normal(0.0, 0.25, size=(1, 16)).astype(np.float32),
        "fc2_b": rng.normal(0.0, 0.04, size=1).astype(np.float32),
    }
    return weights


def save_weights(weights: dict[str, np.ndarray], path: str | Path) -> None:
    np.savez_compressed(path, **weights)


def load_weights(path: str | Path) -> dict[str, np.ndarray]:
    with np.load(path) as data:
        return {key: data[key] for key in data.files}

