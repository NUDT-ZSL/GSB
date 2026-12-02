"""可疑像素/区域检出与注入残余覆盖率核对（要求 6）。"""
from __future__ import annotations

import numpy as np

from .metrics import _box_blur
from .morphology import max_filter
from .utils import GREY_MAX, GREY_MIN


def out_of_range_pixels(corrected_float_stack: np.ndarray) -> np.ndarray:
    """平场后浮点值落在整数有效灰度范围 [0,255] 之外的像素（任焦面）。"""
    below = (corrected_float_stack < GREY_MIN).any(axis=0)
    above = (corrected_float_stack > GREY_MAX).any(axis=0)
    return below | above


def residual_vignette_pixels(
    corrected_stack: np.ndarray,
    gain_stack: np.ndarray,
    residual_threshold: float = 0.22,
    smooth_radius: int = 18,
    structure_mask: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """暗角残余检测：平场后照明背景相对中心仍存在的衰减超阈值（要求 6）。

    返回（融合层面掩码, 逐焦面掩码栈）。
    """
    per_focus = np.empty_like(gain_stack, dtype=bool)
    n_focus, height, width = gain_stack.shape
    center = (
        slice(height // 2 - 8, height // 2 + 8),
        slice(width // 2 - 8, width // 2 + 8),
    )
    for k in range(gain_stack.shape[0]):
        illumination = _box_blur(corrected_stack[k], smooth_radius)
        center_value = float(illumination[center].mean())
        attenuation = 1.0 - illumination / max(center_value, 1e-8)
        candidates = attenuation > residual_threshold
        if structure_mask is not None:
            # 镶口暗缝等真实暗结构不属于暗角残余；膨胀掩膜覆盖平滑扩散邻域
            protected = max_filter(np.asarray(structure_mask, dtype=np.uint8), smooth_radius)
            candidates = candidates & (protected == 0)
        per_focus[k] = candidates
    fused_mask = per_focus.any(axis=0)
    return fused_mask, per_focus


def substandard_corners(
    corrected_stack: np.ndarray,
    corner_fraction: float = 0.14,
    center_band: float = 0.25,
    ratio_threshold: float = 0.90,
) -> list[dict]:
    """逐焦面角落区域校正后仍不达标：角落均值低于中心区域均值的 90%。"""
    n_focus, height, width = corrected_stack.shape
    ch, cw = int(height * corner_fraction), int(width * corner_fraction)
    bh = int(height * center_band)
    bw = int(width * center_band)
    corners = {
        "top_left": (slice(0, ch), slice(0, cw)),
        "top_right": (slice(0, ch), slice(width - cw, width)),
        "bottom_left": (slice(height - ch, height), slice(0, cw)),
        "bottom_right": (slice(height - ch, height), slice(width - cw, width)),
    }
    center = (
        slice(height // 2 - bh, height // 2 + bh),
        slice(width // 2 - bw, width // 2 + bw),
    )
    findings = []
    for k in range(n_focus):
        center_mean = float(corrected_stack[k][center].mean())
        for name, sl in corners.items():
            corner_mean = float(corrected_stack[k][sl].mean())
            ratio = corner_mean / max(center_mean, 1e-8)
            if ratio < ratio_threshold:
                findings.append(
                    {
                        "focus_index": k,
                        "corner": name,
                        "corner_mean": round(corner_mean, 3),
                        "center_mean": round(center_mean, 3),
                        "ratio": round(ratio, 4),
                    }
                )
    return findings


def build_suspicious_list(
    oor_mask: np.ndarray,
    residual_mask: np.ndarray,
    max_rows: int = 400,
) -> list[dict]:
    """合并越界与暗角残余像素，输出复核清单（限量，含原因标签与坐标）。"""
    reasons = np.full(oor_mask.shape, "", dtype=object)
    reasons[residual_mask] = "vignette_residual"
    both = oor_mask & residual_mask
    reasons[both] = "out_of_range+vignette_residual"
    only_oor = oor_mask & ~residual_mask
    reasons[only_oor] = "out_of_range"
    ys, xs = np.nonzero(oor_mask | residual_mask)
    rows = [
        {"y": int(y), "x": int(x), "reason": str(reasons[y, x])}
        for y, x in zip(ys[:max_rows], xs[:max_rows])
    ]
    return rows


def injection_coverage(
    suspicious_mask: np.ndarray,
    patch: tuple[int, int, int, int],
) -> dict:
    """与人为注入的暗角残余斑块比对，确认清单覆盖注入位置（验收）。"""
    px, py, pw, ph = patch
    injected = np.zeros(suspicious_mask.shape, dtype=bool)
    injected[py:py + ph, px:px + pw] = True
    covered = injected & suspicious_mask
    return {
        "injected_pixels": int(injected.sum()),
        "covered_pixels": int(covered.sum()),
        "coverage_ratio": round(float(covered.sum()) / max(int(injected.sum()), 1), 4),
        "patch_xywh": list(patch),
    }
