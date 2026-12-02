"""校正前后的通道相关性、噪声放大比与裂缝边缘带细节统计。"""

from __future__ import annotations

import numpy as np

from .imaging import highpass, sobel_magnitude, segment_masks


def _region_slice(cube: np.ndarray, bbox: list[int]) -> np.ndarray:
    y0, x0, y1, x1 = bbox
    return cube[:, y0:y1, x0:x1]


def correlation_matrix(cube: np.ndarray, bbox: list[int] | None = None,
                       hp_sigma: float | None = None) -> np.ndarray:
    """计算 C×C Pearson 相关矩阵；hp_sigma 给定时先做高通去趋势。"""
    data = _region_slice(cube, bbox) if bbox is not None else cube
    if hp_sigma is not None and hp_sigma > 0:
        data = np.stack([highpass(data[c], hp_sigma) for c in range(data.shape[0])])
    flat = data.reshape(data.shape[0], -1)
    if flat.shape[1] < 2:
        return np.full((data.shape[0], data.shape[0]), np.nan)
    return np.corrcoef(flat)


def pair_records(corr_before: np.ndarray, corr_after: np.ndarray,
                 corr_clean: np.ndarray | None, channel_ids: list[str]) -> list[dict]:
    records = []
    c_count = len(channel_ids)
    for i in range(c_count):
        for j in range(i + 1, c_count):
            before = float(corr_before[i, j])
            after = float(corr_after[i, j])
            clean = float(corr_clean[i, j]) if corr_clean is not None else None
            records.append({
                "pair": f"{channel_ids[i]}~{channel_ids[j]}",
                "channel_i": channel_ids[i],
                "channel_j": channel_ids[j],
                "index_i": i,
                "index_j": j,
                "r_before": before,
                "r_after": after,
                "r_clean": clean,
                "r_change_after_before": after - before,
                "abs_r_before": abs(before),
                "abs_r_after": abs(after),
                "abs_reduction": abs(before) - abs(after),
                "distance_to_clean": (abs(after - clean)
                                      if clean is not None and np.isfinite(clean) else None),
            })
    return records


def noise_for_region(obs_dc: np.ndarray, corrected: np.ndarray,
                     clean: np.ndarray | None, bbox: list[int],
                     hp_sigma: float) -> list[dict]:
    """区域内各通道高通残差标准差及放大比。"""
    rows = []
    c_count = obs_dc.shape[0]
    for c in range(c_count):
        before_hp = highpass(_region_slice(obs_dc[c:c + 1], bbox)[0], hp_sigma)
        after_hp = highpass(_region_slice(corrected[c:c + 1], bbox)[0], hp_sigma)
        std_before = float(before_hp.std())
        std_after = float(after_hp.std())
        row = {
            "channel_index": c,
            "std_before": std_before,
            "std_after": std_after,
            "noise_amplification": std_after / max(std_before, 1e-9),
        }
        if clean is not None:
            clean_hp = highpass(_region_slice(clean[c:c + 1], bbox)[0], hp_sigma)
            std_clean = float(clean_hp.std())
            row["std_clean"] = std_clean
            row["amp_vs_clean"] = std_after / max(std_clean, 1e-9)
        rows.append(row)
    return rows


def _local_contrast(channel_img: np.ndarray, core_mask: np.ndarray,
                    flank_mask: np.ndarray) -> float:
    """裂缝核（暗）与边缘侧翼（亮）的均值差作为局部对比度。"""
    core_vals = channel_img[core_mask]
    flank_vals = channel_img[flank_mask]
    if core_vals.size >= 10 and flank_vals.size >= 10:
        return float(flank_vals.mean() - core_vals.mean())
    band = core_mask | flank_mask
    vals = channel_img[band]
    if vals.size < 4:
        return float("nan")
    return float(np.percentile(vals, 90) - np.percentile(vals, 10))


def evaluate_edge_band(manifest: dict, obs_dc: np.ndarray,
                       corrected: np.ndarray, cfg: dict,
                       clean: np.ndarray | None = None) -> dict:
    """对每个裂缝边缘片段 × 通道比较梯度幅值与局部对比度。"""
    edge_cfg = cfg["edge"]
    sample_cfg = cfg["sample"]
    h, w = manifest["shape"]
    core_r = float(sample_cfg["crack_core_radius_px"])
    band_r = float(sample_cfg["edge_band_radius_px"])
    channel_ids = manifest["channel_ids"]

    grad_before = [sobel_magnitude(obs_dc[c]) for c in range(len(channel_ids))]
    grad_after = [sobel_magnitude(corrected[c]) for c in range(len(channel_ids))]
    grad_clean = ([sobel_magnitude(clean[c]) for c in range(len(channel_ids))]
                  if clean is not None else None)

    segment_rows = []
    worst = None
    for region in manifest["regions"]:
        if region["kind"] != "edge_band":
            continue
        polyline = region["polyline"]
        masks = segment_masks(polyline, h, w, core_r, band_r)
        if not masks:
            continue
        core_mask, band_mask, bbox = masks[0]
        flank_mask = band_mask & ~core_mask
        for c, cid in enumerate(channel_ids):
            g_before = float(grad_before[c][band_mask].mean())
            g_after = float(grad_after[c][band_mask].mean())
            c_before = _local_contrast(obs_dc[c], core_mask, flank_mask)
            c_after = _local_contrast(corrected[c], core_mask, flank_mask)
            g_clean = float(grad_clean[c][band_mask].mean()) if grad_clean else None
            c_clean = (_local_contrast(clean[c], core_mask, flank_mask)
                       if clean is not None else None)
            contrast_drop = max(0.0, (c_before - c_after) / max(abs(c_before), 1e-9))
            row = {
                "segment_id": region["id"],
                "segment_index": region["index"],
                "bbox": bbox,
                "channel": cid,
                "channel_index": c,
                "gradient_before": g_before,
                "gradient_after": g_after,
                "gradient_rel_change": (g_after - g_before) / max(g_before, 1e-9),
                "contrast_before": c_before,
                "contrast_after": c_after,
                "contrast_drop_ratio": contrast_drop,
            }
            if g_clean is not None:
                row["gradient_clean"] = g_clean
                row["gradient_preservation_vs_clean"] = g_after / max(g_clean, 1e-9)
            if c_clean is not None and np.isfinite(c_clean):
                row["contrast_clean"] = c_clean
                row["contrast_preservation_vs_clean"] = c_after / max(abs(c_clean), 1e-9)
            segment_rows.append(row)
            if worst is None or contrast_drop > worst["contrast_drop_ratio"]:
                worst = row

    limit = float(edge_cfg["contrast_drop_limit"])
    max_drop = max((row["contrast_drop_ratio"] for row in segment_rows), default=0.0)
    flagged = bool(max_drop > limit)

    gradient_rows = [
        {"segment_id": r["segment_id"], "channel": r["channel"],
         "bbox": r["bbox"], "gradient_before": r["gradient_before"],
         "gradient_after": r["gradient_after"],
         "gradient_rel_change": r["gradient_rel_change"],
         "gradient_preservation_vs_clean": r.get("gradient_preservation_vs_clean")}
        for r in segment_rows
    ]
    grad_pres = [r["gradient_preservation_vs_clean"] for r in segment_rows
                 if r.get("gradient_preservation_vs_clean") is not None]
    contrast_pres = [r["contrast_preservation_vs_clean"] for r in segment_rows
                     if r.get("contrast_preservation_vs_clean") is not None
                     and np.isfinite(r["contrast_preservation_vs_clean"])]
    return {
        "segments": segment_rows,
        "gradient_detail": gradient_rows,
        "worst_contrast_drop": worst,
        "contrast_drop_limit": limit,
        "max_contrast_drop": float(max_drop),
        "flagged": flagged,
        "flag_reason": (
            f"边缘带最大对比度下降 {max_drop:.4f} 超过配置限度 {limit:.4f}"
            if flagged else None),
        "gradient_mean_ratio": float(np.mean(
            [r["gradient_after"] / max(r["gradient_before"], 1e-9)
             for r in segment_rows])) if segment_rows else None,
        "detail_preservation_gradient_vs_clean":
            float(np.mean(grad_pres)) if grad_pres else None,
        "detail_preservation_contrast_vs_clean":
            float(np.mean(contrast_pres)) if contrast_pres else None,
        "min_detail_preservation_contrast":
            float(np.min(contrast_pres)) if contrast_pres else None,
    }
