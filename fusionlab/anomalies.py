"""声学异常区域响应保留率（逐区域）与权重压制削减清单。

响应统一在声学强度量纲上度量：对每个真值椭圆区域，取区域内均值减去
外围环形背景中位数作为异常对比度。保留率为融合后对比度相对声学原始
对比度的比值：

    retention_i = clip((C_fused_i) / (C_acoustic_i + eps), 0, 2)

同时报告工程师朴素等权平均的保留率作为对照，以及区域内第 0 级声学权重
均值，用于判定是否因权重压制被削减。
"""
from __future__ import annotations

from typing import Any, Dict, List

import numpy as np

from .config import FusionConfig
from .filters import dilate_mask
from .generator import AnomalyRegion


def _region_contrast(response: np.ndarray, region_mask: np.ndarray, ring_mask: np.ndarray) -> tuple[float, float, float]:
    inside_mean = float(response[region_mask].mean()) if region_mask.any() else 0.0
    background = float(np.median(response[ring_mask])) if ring_mask.any() else float(np.median(response))
    return inside_mean, background, max(0.0, inside_mean - background)


def evaluate_anomalies(
    regions: List[AnomalyRegion],
    acoustic_intensity: np.ndarray,
    fused_response: np.ndarray,
    naive_scalar: np.ndarray,
    weight_l0: np.ndarray,
    config: FusionConfig,
    structure_mask: np.ndarray | None = None,
) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    suppressed: List[Dict[str, Any]] = []
    anomaly_union = np.zeros_like(acoustic_intensity, dtype=bool)
    for region in regions:
        anomaly_union |= region.mask
    structure_band = dilate_mask(structure_mask, 2) if structure_mask is not None else None

    for region in regions:
        region_mask = region.mask
        ring = dilate_mask(region_mask, config.anomaly_ring_dilate) & (~region_mask)
        # 结构感知：背景环排除结构边缘强回波带与其它异常真值，避免背景被污染
        if structure_band is not None:
            ring &= ~structure_band
        ring &= ~(anomaly_union & ~region_mask)

        ac_mean, ac_bg, ac_contrast = _region_contrast(acoustic_intensity, region_mask, ring)
        fu_mean, fu_bg, fu_contrast = _region_contrast(fused_response, region_mask, ring)
        nv_mean, nv_bg, nv_contrast = _region_contrast(naive_scalar, region_mask, ring)

        retention = float(np.clip(fu_contrast / (ac_contrast + 1e-9), 0.0, 2.0))
        naive_retention = float(np.clip(nv_contrast / (ac_contrast + 1e-9), 0.0, 2.0))
        weight_mean = float(weight_l0[region_mask].mean()) if region_mask.any() else 0.0
        weight_min = float(weight_l0[region_mask].min()) if region_mask.any() else 0.0

        passes = retention >= config.anomaly_min_retention
        suppressed_by_weight = retention < config.anomaly_suppressed_report
        row = {
            "region_id": region.region_id,
            "name": region.name,
            "component_id": region.component_id,
            "center_xy": [round(region.cx, 2), round(region.cy, 2)],
            "area_pixels": int(region_mask.sum()),
            "acoustic_inside_mean": round(ac_mean, 5),
            "acoustic_background": round(ac_bg, 5),
            "acoustic_contrast": round(ac_contrast, 5),
            "fused_inside_mean": round(fu_mean, 5),
            "fused_background": round(fu_bg, 5),
            "fused_contrast": round(fu_contrast, 5),
            "retention_rate": round(retention, 4),
            "naive_avg_retention_rate": round(naive_retention, 4),
            "weight_acoustic_mean_l0": round(weight_mean, 4),
            "weight_acoustic_min_l0": round(weight_min, 4),
            "passes_min_retention": bool(passes),
            "suppressed_by_weights": bool(suppressed_by_weight),
        }
        rows.append(row)
        if suppressed_by_weight:
            suppressed.append({
                "region_id": region.region_id,
                "name": region.name,
                "component_id": region.component_id,
                "retention_rate": row["retention_rate"],
                "weight_acoustic_mean_l0": row["weight_acoustic_mean_l0"],
                "reason": (
                    f"融合后异常对比度保留率 {retention:.3f} 低于削减报告线 "
                    f"{config.anomaly_suppressed_report:.2f}（区域内 L0 平均声学权重 "
                    f"{weight_mean:.3f}），权重策略对该区域声学分量有实质性压制"
                ),
            })

    all_pass = all(row["passes_min_retention"] for row in rows)
    return {
        "threshold_min_retention": config.anomaly_min_retention,
        "suppressed_report_threshold": config.anomaly_suppressed_report,
        "regions": rows,
        "suppressed_regions": suppressed,
        "all_regions_pass": bool(all_pass),
        "mean_retention": round(float(np.mean([r["retention_rate"] for r in rows])), 4),
        "mean_naive_retention": round(float(np.mean([r["naive_avg_retention_rate"] for r in rows])), 4),
    }
