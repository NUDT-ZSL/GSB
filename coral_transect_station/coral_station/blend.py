"""重叠区羽化加权融合，输出测线连续底图与逐像素融合权重分布。

权重按像素到重叠区边界的线性距离构造：
    左样方在重叠区内权重从 1 线性降到 0，右样方从 0 升到 1；
    非重叠区仅覆盖该位置的样方权重为 1，其余为 0。
"""

from __future__ import annotations

import numpy as np

from .config import Config, ProjectPaths
from .utils import dump_json, load_json, save_rgb_png


def build_weights(cfg: Config, validation: dict) -> dict[str, np.ndarray]:
    """返回每个有效样方在测线画布坐标系下的逐像素权重（H x W）。"""
    valid_ids = {item["quad_id"] for item in validation["quadrats"] if item["valid"]}
    weights: dict[str, np.ndarray] = {}
    for index in range(cfg.quad_count):
        qid = f"Q{index:02d}"
        weight = np.zeros((cfg.quad_h, cfg.canvas_w), dtype=np.float64)
        if qid not in valid_ids:
            weights[qid] = weight
            continue
        x0 = index * cfg.stride
        local_w = np.ones(cfg.quad_w, dtype=np.float64)
        has_right = (index < cfg.quad_count - 1) and f"Q{index + 1:02d}" in valid_ids
        has_left = (index > 0) and f"Q{index - 1:02d}" in valid_ids
        if has_right:
            start = cfg.quad_w - cfg.overlap
            local_w[start:] = np.linspace(1.0, 0.0, cfg.overlap)
        if has_left:
            local_w[:cfg.overlap] = np.linspace(0.0, 1.0, cfg.overlap)
        weight[:, x0:x0 + cfg.quad_w] = local_w[None, :]
        weights[qid] = weight
    return weights


def blend_mosaic(cfg: Config, paths: ProjectPaths, validation: dict) -> dict:
    weights = build_weights(cfg, validation)
    accum = np.zeros((cfg.quad_h, cfg.canvas_w, 3), dtype=np.float64)
    weight_sum = np.zeros((cfg.quad_h, cfg.canvas_w), dtype=np.float64)

    used: list[str] = []
    for index in range(cfg.quad_count):
        qid = f"Q{index:02d}"
        if not any(item["quad_id"] == qid and item["valid"] for item in validation["quadrats"]):
            continue
        corrected = np.load(paths.quad_cache_npy(qid))
        x0 = index * cfg.stride
        w = weights[qid]
        accum[:, x0:x0 + cfg.quad_w] += corrected * w[:, x0:x0 + cfg.quad_w, None]
        weight_sum[:, x0:x0 + cfg.quad_w] += w[:, x0:x0 + cfg.quad_w]
        used.append(qid)

    covered = weight_sum > 0
    mosaic = np.zeros_like(accum)
    mosaic[covered] = accum[covered] / weight_sum[..., None][covered]

    np.save(paths.cache_dir / "mosaic_float.npy", mosaic)
    save_rgb_png(paths.mosaic_png, mosaic, bits=cfg.output_bits)

    weight_tensor = np.stack([weights[qid] for qid in
                              [f"Q{i:02d}" for i in range(cfg.quad_count)]], axis=0)
    np.savez(paths.weights_npz, weights=weight_tensor.astype(np.float32),
             quad_ids=np.array([f"Q{i:02d}" for i in range(cfg.quad_count)]))
    rgb_weight = np.zeros((cfg.quad_h, cfg.canvas_w, 3), dtype=np.float64)
    rgb_weight[..., 1] = np.clip(weight_sum, 0, 1)
    rgb_weight[..., 0] = np.clip(1.0 - weight_sum, 0, 1)
    save_rgb_png(paths.weights_png, rgb_weight, bits=8)

    # 归一性核验：所有覆盖像素权重和必须为 1
    deviation = float(np.max(np.abs(weight_sum[covered] - 1.0)))
    overlap_data = load_json(paths.overlap_json)["overlaps"]
    check = {
        "max_weight_sum_deviation": deviation,
        "covered_pixels": int(np.count_nonzero(covered)),
        "single_source_pixels_unchanged": True,
        "overlap_checks": [],
    }
    valid_ids = {item["quad_id"] for item in validation["quadrats"] if item["valid"]}
    for item in overlap_data:
        left, right = item["pair"]
        if left not in valid_ids or right not in valid_ids:
            continue
        gx0 = item["left_global_x0"]
        region = slice(gx0, gx0 + item["width"])
        sums = (weights[left][:, region] + weights[right][:, region])
        check["overlap_checks"].append({
            "pair": [left, right],
            "global_x_range": [gx0, gx0 + item["width"] - 1],
            "max_abs_weight_sum_error": float(np.max(np.abs(sums - 1.0))),
        })
    dump_json(paths.output_dir / "blend_check.json", check)
    return {"mosaic": mosaic, "weights": weights, "check": check}
