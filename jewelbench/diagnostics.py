"""逐像素诊断输出与固定种子重放的逐字节一致性校验。"""

from __future__ import annotations

import hashlib

import numpy as np

from .pipeline import PipelineResult


def per_pixel_diagnostics(result: PipelineResult, focus: int = 0) -> dict:
    """返回包围盒范围内的 alpha、覆盖率、接缝亮度跨度与归因标签。"""
    y0, y1, x0, x1 = result.diagnostic_bbox
    fr = result.focus_results[focus]
    coverage = fr.alpha_result.coverage_est
    alpha = fr.composite_result.alpha_effective
    seam = fr.seam
    return {
        "bbox": (y0, y1, x0, x1),
        "alpha": alpha[y0:y1, x0:x1],
        "coverage_estimate": coverage[y0:y1, x0:x1],
        "seam_luma_span": seam.pixel_luma_span[y0:y1, x0:x1],
        "seam_hue_deviation": seam.pixel_hue_dev[y0:y1, x0:x1],
        "attribution": seam.attribution[y0:y1, x0:x1],
    }


def segment_summary(result: PipelineResult, focus: int = 0) -> list:
    return result.focus_results[focus].seam.segment_summary


def _array_hashes(sample) -> dict:
    """对生成器的全部数组产出计算确定性 SHA-256。"""
    keys = [
        "images", "gain_truth", "vignette_field", "facet_mask", "bezel_mask",
        "protected_mask", "repaint_mask", "repaint_clean_mask", "spots",
        "sector_labels", "seam_mask", "seam_segment_id", "seam_coverage_truth",
        "coverage_truth", "repaint_layer", "bleed_truth", "wrong_order_truth",
        "luma_span_truth", "hue_dev_truth",
    ]
    out = {}
    for key in keys:
        arr = np.ascontiguousarray(getattr(sample, key))
        out[key] = hashlib.sha256(arr.tobytes()).hexdigest()
    return out


def replay_consistency(cfg) -> dict:
    """用同一组参数生成两次，逐字段比较并核对哈希逐字节一致。"""
    from .generator import generate_sample

    s1 = generate_sample(cfg)
    s2 = generate_sample(cfg)
    hashes1 = _array_hashes(s1)
    hashes2 = _array_hashes(s2)
    identical = hashes1 == hashes2
    field_equal = {}
    for key in hashes1:
        field_equal[key] = bool(
            np.array_equal(getattr(s1, key), getattr(s2, key), equal_nan=True)
        )
    return {
        "byte_identical": bool(identical and all(field_equal.values())),
        "hashes_run_1": hashes1,
        "hashes_run_2": hashes2,
        "field_equal": field_equal,
    }
