"""Lab 色相/饱和度概率分布建模与印章/文字初始掩膜。

流程：
1. 用高置信颜色规则在本页扫描图内自取朱红种子与黑色墨迹种子（不使用真值）；
2. 在 Lab 色相-饱和度二维直方图（高斯平滑）+ Lab 明度高斯上建立两类概率分布；
3.  Bayes 对数似然差得到初始归属，概率接近的歧义像素按饱和度/明度梯度
   做梯度感知的邻域标签松弛细化；
4. 输出初始掩膜、概率图与色相/饱和度分布统计。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image, ImageFilter

from .imaging import blur_float, dilate, gaussian_blur, sobel_xy
from .lab import lab_features, rgb_hsv_saturation, rgb_to_lab

HUE_BINS = 36          # 每 10 度
SAT_BINS = 24           # sat in [0, 1.2]
SAT_MAX = 1.2


@dataclass
class Segmentation:
    seal_mask_init: np.ndarray
    text_mask_init: np.ndarray
    seal_prob: np.ndarray
    text_prob: np.ndarray
    margin: np.ndarray
    ambiguous: np.ndarray
    refine_conf: np.ndarray
    lab: np.ndarray
    feats: dict[str, np.ndarray]
    stats: dict[str, Any] = field(default_factory=dict)


def _smooth_hist2d(hist: np.ndarray, sigma: float = 1.1) -> np.ndarray:
    radius = max(1, int(round(3 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-(x * x) / (2 * sigma * sigma))
    kernel /= kernel.sum()
    h = hist.astype(np.float32)
    pad = radius
    hp = np.pad(h, ((pad, pad), (0, 0)), mode="edge")
    out = np.zeros_like(h)
    for i, kw in enumerate(kernel):
        out += kw * hp[i:i + h.shape[0], :]
    hp2 = np.pad(out, ((0, 0), (pad, pad)), mode="edge")
    out2 = np.zeros_like(out)
    for i, kw in enumerate(kernel):
        out2 += kw * hp2[:, i:i + h.shape[1]]
    return out2 / (out2.sum() + 1e-12)


def _gauss_logpdf(x: np.ndarray, mu: float, sigma: float) -> np.ndarray:
    sigma = max(float(sigma), 1.5)
    return -0.5 * (((x - mu) / sigma) ** 2 + np.log(2 * np.pi) + 2 * np.log(sigma))


def _hist_loglik(feat_hue: np.ndarray, feat_sat: np.ndarray, density: np.ndarray) -> np.ndarray:
    hb = np.clip((feat_hue / 360.0 * HUE_BINS).astype(np.int32), 0, HUE_BINS - 1)
    sb = np.clip((feat_sat / SAT_MAX * SAT_BINS).astype(np.int32), 0, SAT_BINS - 1)
    d = density[hb, sb]
    return np.log(d + 1e-9).astype(np.float32)


def segment_page(scan: np.ndarray, *, page_id: str | None = None) -> Segmentation:
    rgb = scan.astype(np.uint8)
    lab = rgb_to_lab(rgb)
    feats = lab_features(lab)
    L, hue, chroma, sat = feats["L"], feats["hue"], feats["chroma"], feats["sat"]
    hsv_sat = rgb_hsv_saturation(rgb)
    R = rgb[..., 0].astype(np.float32)
    G = rgb[..., 1].astype(np.float32)
    B = rgb[..., 2].astype(np.float32)
    redness = R - (G + B) * 0.5

    # ---- 1. 高置信种子（仅依赖图像自身颜色）
    red_seed = (redness > 24.0) & (R > 110) & (L < 78) & (hue < 85) & (chroma > 16)
    ink_seed = (L < 50.0) & (chroma < 24.0) & (redness < 18.0)
    # 种子去连通杂点：简单要求邻域支持（用膨胀后计数代价高，这里直接用足够样本）
    n_red = int(red_seed.sum())
    n_ink = int(ink_seed.sum())

    # ---- 2. 色相-饱和度分布 + 明度高斯
    hue_s = hue[red_seed]
    sat_s = np.clip(sat[red_seed], 0, SAT_MAX)
    hue_i = hue[ink_seed]
    sat_i = np.clip(sat[ink_seed], 0, SAT_MAX)
    hist_s = np.zeros((HUE_BINS, SAT_BINS), dtype=np.float32)
    hist_i = np.zeros((HUE_BINS, SAT_BINS), dtype=np.float32)
    if hue_s.size:
        hb = np.clip((hue_s / 360 * HUE_BINS).astype(int), 0, HUE_BINS - 1)
        sb = np.clip((sat_s / SAT_MAX * SAT_BINS).astype(int), 0, SAT_BINS - 1)
        np.add.at(hist_s, (hb, sb), 1.0)
    if hue_i.size:
        hb = np.clip((hue_i / 360 * HUE_BINS).astype(int), 0, HUE_BINS - 1)
        sb = np.clip((sat_i / SAT_MAX * SAT_BINS).astype(int), 0, SAT_BINS - 1)
        np.add.at(hist_i, (hb, sb), 1.0)
    dens_s = _smooth_hist2d(hist_s)
    dens_i = _smooth_hist2d(hist_i)

    L_s = L[red_seed]
    L_i = L[ink_seed]
    mu_s, sig_s = float(L_s.mean()) if L_s.size else 50.0, float(L_s.std()) if L_s.size else 12.0
    mu_i, sig_i = float(L_i.mean()) if L_i.size else 16.0, float(L_i.std()) if L_i.size else 7.0
    sig_s = max(sig_s, 6.0)
    sig_i = max(sig_i, 4.0)

    ll_s = _hist_loglik(hue, np.clip(sat, 0, SAT_MAX), dens_s) + 0.6 * _gauss_logpdf(L, mu_s, sig_s)
    ll_i = _hist_loglik(hue, np.clip(sat, 0, SAT_MAX), dens_i) + 0.6 * _gauss_logpdf(L, mu_i, sig_i)
    margin = (ll_s - ll_i).astype(np.float32)
    # 稳定 sigmoid 概率（两类等先验）
    seal_prob = 1.0 / (1.0 + np.exp(-np.clip(margin, -30, 30)))
    text_prob = 1.0 - seal_prob

    # ---- 3. 置信标签 + 歧义集合
    candidate = (L < 118.0) | (redness > 12.0)
    strong_seal = (margin > 2.2) & candidate & (chroma > 14.0)
    strong_text = (margin < -2.2) & (L < 66.0) & (chroma < 30.0)
    ambiguous = (np.abs(margin) <= 2.2) & candidate & ~strong_seal & ~strong_text

    label = np.zeros(L.shape, dtype=np.uint8)  # 0 背景 1 印章 2 文字
    label[strong_seal] = 1
    label[strong_text] = 2

    # ---- 4. 饱和度/明度梯度感知的歧义松弛细化
    gsat_x, gsat_y = sobel_xy(hsv_sat)
    gL_x, gL_y = sobel_xy(L / 100.0)
    grad_mag = np.hypot(gsat_x, gsat_y) + 0.6 * np.hypot(gL_x, gL_y)
    refine_conf = np.ones(L.shape, dtype=np.float32)
    refine_conf[ambiguous] = 0.0
    work = label.copy()
    amb = ambiguous.copy()
    for _round in range(5):
        if not amb.any():
            break
        ys, xs = np.where(amb)
        new_labels = work[amb].copy()
        confs = refine_conf[amb].copy()
        # 向量化邻域投票（8 邻域）
        votes_s = np.zeros(ys.shape[0], dtype=np.float32)
        votes_t = np.zeros(ys.shape[0], dtype=np.float32)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                ny = np.clip(ys + dy, 0, L.shape[0] - 1)
                nx = np.clip(xs + dx, 0, L.shape[1] - 1)
                nb_lab = work[ny, nx]
                d_sat = np.abs(hsv_sat[ys, xs] - hsv_sat[ny, nx])
                d_L = np.abs(L[ys, xs] - L[ny, nx])
                edge_w = np.exp(-((d_sat / 0.18) ** 2 + (d_L / 14.0) ** 2))
                # 高梯度边界降低跨边传播权重
                edge_w *= np.exp(-(grad_mag[ys, xs] / 25.0) ** 2 * 0.5)
                w = edge_w * (1.0 + 0.5 * refine_conf[ny, nx])
                votes_s += np.where(nb_lab == 1, w, 0.0)
                votes_t += np.where(nb_lab == 2, w, 0.0)
        total = votes_s + votes_t + 1e-6
        assign_s = votes_s > votes_t
        new_labels = np.where(assign_s, 1, 2)
        confs = np.maximum(votes_s, votes_t) / total
        # 仅当邻域存在支持时赋值
        supported = total > 0.25
        upd_y, upd_x = ys[supported], xs[supported]
        work[upd_y, upd_x] = new_labels[supported]
        refine_conf[upd_y, upd_x] = np.clip(confs[supported], 0.0, 1.0)
        amb[upd_y, upd_x] = False
    label = work

    seal_mask_init = label == 1
    text_mask_init = label == 2
    # 小连通噪点清理（保留主体；仅移除 < 12px 的孤立块）
    seal_mask_init = _remove_small_components(seal_mask_init, min_area=12)
    text_mask_init = _remove_small_components(text_mask_init, min_area=10)

    stats = _build_stats(
        page_id=page_id, n_red=n_red, n_ink=n_ink,
        red_seed=red_seed, ink_seed=ink_seed,
        hist_s=hist_s, hist_i=hist_i, dens_s=dens_s, dens_i=dens_i,
        mu_s=mu_s, sig_s=sig_s, mu_i=mu_i, sig_i=sig_i,
        L=L, hue=hue, chroma=chroma, sat=sat, hsv_sat=hsv_sat,
        seal_mask=seal_mask_init, text_mask=text_mask_init,
        ambiguous=ambiguous, refine_conf=refine_conf, margin=margin,
    )
    return Segmentation(
        seal_mask_init=seal_mask_init, text_mask_init=text_mask_init,
        seal_prob=seal_prob, text_prob=text_prob, margin=margin,
        ambiguous=ambiguous, refine_conf=refine_conf, lab=lab, feats=feats, stats=stats,
    )


def _remove_small_components(mask: np.ndarray, min_area: int) -> np.ndarray:
    from .imaging import connected_components

    labels, n = connected_components(mask, min_area=1)
    if n == 0:
        return mask
    keep = np.zeros_like(mask)
    for lid in range(1, n + 1):
        comp = labels == lid
        if comp.sum() >= min_area:
            keep |= comp
    return keep


def _circular_mean(angles: np.ndarray) -> float:
    if angles.size == 0:
        return 0.0
    rad = np.radians(angles)
    return float((np.degrees(np.arctan2(np.sin(rad).mean(), np.cos(rad).mean())) + 360) % 360)


def _build_stats(**kw: Any) -> dict[str, Any]:
    hue = kw["hue"]
    sat = kw["sat"]
    L = kw["L"]
    hist_s = kw["hist_s"]
    hist_i = kw["hist_i"]

    def hist_records(hist: np.ndarray) -> list[list[float]]:
        return [[round(float(hist[h, s]), 1) for s in range(SAT_BINS)] for h in range(HUE_BINS)]

    red_seed = kw["red_seed"]
    ink_seed = kw["ink_seed"]
    stats = {
        "page_id": kw.get("page_id"),
        "color_space": "CIE Lab D65; hue=atan2(b*,a*) deg; saturation=C*/(L*+8)",
        "seed_counts": {"seal_red": kw["n_red"], "black_ink": kw["n_ink"]},
        "seal_model": {
            "L_mean": round(kw["mu_s"], 2), "L_std": round(kw["sig_s"], 2),
            "hue_circular_mean_deg": round(_circular_mean(hue[red_seed]), 2),
            "chroma_mean": round(float(kw["chroma"][red_seed].mean()), 2) if red_seed.any() else None,
            "sat_mean": round(float(sat[red_seed].mean()), 3) if red_seed.any() else None,
            "hue_sat_hist": hist_records(hist_s),
        },
        "ink_model": {
            "L_mean": round(kw["mu_i"], 2), "L_std": round(kw["sig_i"], 2),
            "hue_circular_mean_deg": round(_circular_mean(hue[ink_seed]), 2),
            "chroma_mean": round(float(kw["chroma"][ink_seed].mean()), 2) if ink_seed.any() else None,
            "sat_mean": round(float(sat[ink_seed].mean()), 3) if ink_seed.any() else None,
            "hue_sat_hist": hist_records(hist_i),
        },
        "page_distribution": {
            "hue_percentiles_deg": [round(float(x), 1) for x in np.percentile(hue, [1, 25, 50, 75, 99])],
            "sat_lab_percentiles": [round(float(x), 3) for x in np.percentile(sat, [1, 25, 50, 75, 99])],
            "L_percentiles": [round(float(x), 1) for x in np.percentile(L, [1, 25, 50, 75, 99])],
            "hsv_sat_mean": round(float(kw["hsv_sat"].mean()), 4),
        },
        "initial_mask_coverage": {
            "seal_init": round(float(kw["seal_mask"].mean()), 6),
            "text_init": round(float(kw["text_mask"].mean()), 6),
        },
        "ambiguous_pixels": int(kw["ambiguous"].sum()),
        "refine_conf_mean_ambiguous": round(float(kw["refine_conf"][kw["ambiguous"]].mean()), 4)
        if kw["ambiguous"].any() else None,
    }
    return stats
