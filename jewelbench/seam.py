"""接缝逐段分析与逐像素三类来源归因。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .generator import Sample

COVERAGE_LABEL = "coverage_estimation_error"
ORDER_LABEL = "composite_order_error"
FLATFIELD_LABEL = "flatfield_residual"
OK_LABEL = "ok"


@dataclass
class SeamResult:
    segment_luma_span: np.ndarray     # (S,) 估计的逐段亮度跨度
    segment_hue_dev: np.ndarray       # (S,) 估计的逐段色相偏差
    over_limit_segments: np.ndarray   # 超过亮度阈值的接缝段编号
    pixel_luma_span: np.ndarray       # (H,W) 像素所属段的亮度跨度
    pixel_hue_dev: np.ndarray
    attribution: np.ndarray           # (H,W) 归因标签（对象 dtype）
    segment_summary: list             # 每段问题定位摘要


def _luma(rgb):
    rgb = rgb.astype(np.float64)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def _hue(rgb):
    rgb = rgb.astype(np.float64)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx, mn = rgb.max(axis=-1), rgb.min(axis=-1)
    delta = mx - mn
    safe = np.where(delta == 0, 1.0, delta)
    hue = np.zeros_like(mx)
    mask = (delta > 1e-9) & (mx == r)
    hue[mask] = (60 * ((g - b) / safe))[mask] % 360
    mask = (delta > 1e-9) & (mx == g)
    hue[mask] = (60 * ((b - r) / safe) + 120)[mask]
    mask = (delta > 1e-9) & (mx == b)
    hue[mask] = (60 * ((r - g) / safe) + 240)[mask]
    return hue


def analyze_seams(sample: Sample, composite: np.ndarray, alpha_eff: np.ndarray,
                  coverage_est: np.ndarray, gain_field: np.ndarray) -> SeamResult:
    cfg: Config = sample.cfg
    h, w = cfg.height, cfg.width
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    rr = np.hypot(xx + 0.5 - cfg.center_x, yy + 0.5 - cfg.center_y)
    luma = _luma(composite)
    hue = _hue(composite)

    n_seg = cfg.seam_segments
    spans = np.zeros(n_seg, dtype=np.float64)
    hues = np.zeros(n_seg, dtype=np.float64)
    for seg_idx in range(n_seg):
        in_band = (sample.seam_segment_id == seg_idx) & (rr < cfg.bezel_inner)
        out_band = (sample.seam_segment_id == seg_idx) & (rr >= cfg.bezel_inner)
        li = luma[in_band].mean() if in_band.any() else 0.0
        lo = luma[out_band].mean() if out_band.any() else 0.0
        spans[seg_idx] = abs(lo - li)
        hi = hue[in_band].mean() if in_band.any() else 0.0
        ho = hue[out_band].mean() if out_band.any() else 0.0
        dh = abs(ho - hi)
        hues[seg_idx] = min(dh, 360.0 - dh)  # 环形色相偏差 0-180

    over_limit = np.flatnonzero(spans > cfg.luma_span_threshold)

    pixel_span = np.zeros((h, w), dtype=np.float64)
    pixel_hue = np.zeros((h, w), dtype=np.float64)
    for s in range(n_seg):
        sel = sample.seam_segment_id == s
        pixel_span[sel] = spans[s]
        pixel_hue[sel] = hues[s]

    # 逐像素三类归因
    coverage_err = np.abs(coverage_est - sample.seam_coverage_truth)
    flat_residual = np.abs(gain_field - sample.gain_truth)
    attribution = np.full((h, w), OK_LABEL, dtype=object)

    order_hit = sample.wrong_order_truth | sample.bleed_truth
    coverage_hit = sample.seam_mask & (coverage_err > 0.25) & ~order_hit
    flat_hit = (
        sample.seam_mask
        & (flat_residual > 0.04)
        & ~order_hit
        & ~coverage_hit
    )
    attribution[order_hit] = ORDER_LABEL
    attribution[coverage_hit] = COVERAGE_LABEL
    attribution[flat_hit] = FLATFIELD_LABEL

    summary = []
    for s in range(n_seg):
        sel = sample.seam_segment_id == s
        counts = {
            COVERAGE_LABEL: int(np.count_nonzero(attribution[sel] == COVERAGE_LABEL)),
            ORDER_LABEL: int(np.count_nonzero(attribution[sel] == ORDER_LABEL)),
            FLATFIELD_LABEL: int(np.count_nonzero(attribution[sel] == FLATFIELD_LABEL)),
        }
        dominant = max(counts, key=counts.get) if any(counts.values()) else OK_LABEL
        summary.append({
            "segment": s,
            "luma_span": float(spans[s]),
            "hue_deviation": float(hues[s]),
            "over_limit": bool(spans[s] > cfg.luma_span_threshold),
            "dominant_cause": dominant if any(counts.values()) else OK_LABEL,
            "counts": counts,
        })

    return SeamResult(
        segment_luma_span=spans,
        segment_hue_dev=hues,
        over_limit_segments=over_limit,
        pixel_luma_span=pixel_span,
        pixel_hue_dev=pixel_hue,
        attribution=attribution,
        segment_summary=summary,
    )
