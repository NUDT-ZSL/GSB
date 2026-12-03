"""固定种子合成器。

在同一进程内用 ``numpy.random.default_rng(seed)`` 生成：
- ``X``: 器物形态特征矩阵，形状 (M, K)，每行一件器物，列按语义特征块排列
  （轮廓曲率 / 口径比例 / 纹饰密度 / 器形对称度，各块通道数由配置声明）；
- ``W``: 参考器型库权重矩阵，形状 (K, N)，每列一个参考器型。

数据带有可解释的结构：每件器物由某个器型原型加噪声生成，另有少量“双器型混合”
器物与两对刻意接近的器型，从而让排序错位现象可复现、可归因。配置可注入极端值
与稀疏零分布；所有注入位置与数值记入 ``meta``，供饱和审计与归因交叉核对。
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class SyntheticData:
    X: np.ndarray                      # (M, K) float64 器物特征
    W: np.ndarray                      # (K, N) float64 器型权重
    blocks: list[dict[str, Any]]       # 特征块定义（含切片边界）
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def n_artifacts(self) -> int:
        return int(self.X.shape[0])

    @property
    def n_types(self) -> int:
        return int(self.W.shape[1])

    @property
    def k(self) -> int:
        return int(self.X.shape[1])


def build_block_layout(feature_blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把配置中的特征块展开为带列切片的布局。"""
    layout: list[dict[str, Any]] = []
    cursor = 0
    for idx, blk in enumerate(feature_blocks):
        width = int(blk["channels"])
        lo, hi = (float(v) for v in blk["nominal_range"])
        layout.append({
            "block_index": idx,
            "name": blk["name"],
            "zh": blk.get("zh", blk["name"]),
            "channels": width,
            "start": cursor,
            "end": cursor + width,
            "cols": list(range(cursor, cursor + width)),
            "nominal_range": [lo, hi],
            "channel_sigma": float(blk.get("channel_sigma", 0.08)),
        })
        cursor += width
    return layout


def generate_matrices(cfg: dict[str, Any]) -> SyntheticData:
    """按配置与固定种子生成 X、W 及完整生成元信息。"""
    seed = int(cfg["seed"])
    rng = np.random.default_rng(seed)

    blocks = build_block_layout(cfg["feature_blocks"])
    k_total = blocks[-1]["end"]
    m = int(cfg["n_artifacts"])
    n = int(cfg["n_types"])

    # 1) 每个器型在每个特征块上的块级基准水平 ------------------------------------------------
    type_block_mean = np.empty((n, len(blocks)), dtype=np.float64)
    for b in blocks:
        lo, hi = b["nominal_range"]
        type_block_mean[:, b["block_index"]] = rng.uniform(lo, hi, size=n)

    # 刻意制造两对“本就接近”的器型：后一型复制前一型的块均值再加微小扰动
    close_pairs: list[dict[str, Any]] = []
    for pair in cfg.get("type_pairs", []):
        a = int(pair["a"]) - 1
        b_idx = int(pair["b"]) - 1
        perturb = float(pair.get("perturb", 0.025))
        delta = rng.normal(0.0, perturb, size=len(blocks))
        type_block_mean[b_idx] = type_block_mean[a] + delta
        close_pairs.append({"type_a": a, "type_b": b_idx,
                            "perturb": perturb, "block_mean_delta": delta.tolist()})

    # 2) 组装器型库权重 W (K, N)：块内通道 = 块基准 + 通道级抖动 ---------------------------
    W = np.empty((k_total, n), dtype=np.float64)
    for b in blocks:
        c0, c1 = b["start"], b["end"]
        sigma = b["channel_sigma"]
        for j in range(n):
            W[c0:c1, j] = type_block_mean[j, b["block_index"]] + \
                rng.normal(0.0, sigma, size=b["channels"])

    # 3) 器物特征 X (M, K)：多数器物 = 所来源器型原型 + 测量噪声 -------------------------
    source_types = rng.integers(0, n, size=m)
    noise_sigma = float(cfg.get("artifact_noise_sigma", 0.08))
    X = np.empty((m, k_total), dtype=np.float64)
    for i in range(m):
        X[i] = W[:, int(source_types[i])] + rng.normal(0.0, noise_sigma, size=k_total)

    # 4) 少量双器型混合器物（落在刻意接近的器型对上），制造 FP 下的接近排序 ---------------
    n_hybrid = int(cfg.get("n_hybrid_artifacts", 0))
    hybrid_specs: list[dict[str, Any]] = []
    if n_hybrid > 0 and close_pairs:
        hybrid_idx = rng.choice(m, size=min(n_hybrid, m), replace=False)
        for h, artifact_i in enumerate(hybrid_idx):
            pair = close_pairs[h % len(close_pairs)]
            a, b_idx = pair["type_a"], pair["type_b"]
            alpha = float(rng.uniform(0.55, 0.75))
            X[int(artifact_i)] = (alpha * W[:, a] + (1.0 - alpha) * W[:, b_idx]
                                  + rng.normal(0.0, noise_sigma * 0.7, size=k_total))
            hybrid_specs.append({"artifact_index": int(artifact_i),
                                 "parents": [a, b_idx], "alpha": alpha})

    # 5) 稀疏分布注入：在指定块上把随机比例的通道置零 -------------------------------------
    sparsity_cfg = cfg.get("sparsity", {}) or {}
    sparse_counts: dict[str, int] = {}
    if sparsity_cfg.get("enabled", False):
        ratio = float(sparsity_cfg.get("ratio", 0.25))
        target_block_names = set(sparsity_cfg.get("blocks", []))
        for b in blocks:
            if b["name"] not in target_block_names:
                continue
            mask = rng.random((m, b["channels"])) < ratio
            sub = X[:, b["cols"]]
            sub[mask] = 0.0
            sparse_counts[b["name"]] = int(mask.sum())

    # 6) 极端值注入：使用派生随机流，保证同种子可复现且不干扰主随机流顺序 -----------------
    extreme_cfg = cfg.get("extreme_injection", {}) or {}
    injected: list[dict[str, Any]] = []
    if extreme_cfg.get("enabled", False):
        ext_rng = np.random.default_rng(
            seed + int(extreme_cfg.get("derived_seed_offset", 104729)))
        magnitude = float(extreme_cfg.get("magnitude", 13.0))
        sign_mode = str(extreme_cfg.get("sign", "random"))

        def pick_sign() -> float:
            if sign_mode == "positive":
                return 1.0
            if sign_mode == "negative":
                return -1.0
            return float(ext_rng.choice([-1.0, 1.0]))

        for _ in range(int(extreme_cfg.get("feature_cells", 0))):
            artifact_i = int(ext_rng.integers(0, m))
            b = blocks[int(ext_rng.integers(0, len(blocks)))]
            k = int(b["cols"][int(ext_rng.integers(0, b["channels"]))])
            value = pick_sign() * magnitude
            old = float(X[artifact_i, k])
            X[artifact_i, k] = value
            injected.append({
                "tensor": "X", "artifact_index": artifact_i, "type_index": None,
                "channel": k, "block": b["name"], "block_zh": b["zh"],
                "old_value": old, "value": float(value),
                "direction": "positive" if value > 0 else "negative",
                "magnitude": abs(float(value)),
            })
        for _ in range(int(extreme_cfg.get("weight_cells", 0))):
            b = blocks[int(ext_rng.integers(0, len(blocks)))]
            k = int(b["cols"][int(ext_rng.integers(0, b["channels"]))])
            type_j = int(ext_rng.integers(0, n))
            value = pick_sign() * magnitude * 0.8
            old = float(W[k, type_j])
            W[k, type_j] = value
            injected.append({
                "tensor": "W", "artifact_index": None, "type_index": type_j,
                "channel": k, "block": b["name"], "block_zh": b["zh"],
                "old_value": old, "value": float(value),
                "direction": "positive" if value > 0 else "negative",
                "magnitude": abs(float(value)),
            })

    if not (np.all(np.isfinite(X)) and np.all(np.isfinite(W))):
        raise RuntimeError("合成矩阵出现非有限值，请检查配置")

    meta = {
        "seed": seed,
        "generator": "pottery_quant.synthetic.generate_matrices",
        "shapes": {"X": [m, k_total], "W": [k_total, n]},
        "block_layout": [{k: v for k, v in b.items() if k != "cols"} | {"cols": b["cols"]}
                         for b in blocks],
        "source_types": [int(v) for v in source_types],
        "close_pairs": close_pairs,
        "hybrid_specs": hybrid_specs,
        "sparse_zero_counts": sparse_counts,
        "injected_extremes": injected,
        "artifact_ids": [f"A{i + 1:03d}" for i in range(m)],
        "type_ids": [f"T{j + 1:02d}" for j in range(n)],
    }
    return SyntheticData(X=X, W=W, blocks=blocks, meta=meta)
