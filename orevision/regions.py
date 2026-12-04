"""画面分区：四角 ROI + 中心 ROI，区域归属与亮度比统计。"""
from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np

REGION_NAMES = ("TL", "TR", "BL", "BR", "C")
CORNER_NAMES = ("TL", "TR", "BL", "BR")


def region_boxes(width: int, height: int, rcfg: Dict[str, Any]) -> Dict[str, Tuple[int, int, int, int]]:
    """返回五个区域的像素矩形 (x0,y0,x1,y1)（半开区间风格的整数边界）。"""
    cw = rcfg["corner_w_ratio"] * width
    ch = rcfg["corner_h_ratio"] * height
    hw = rcfg["center_half_w_ratio"] * width
    hh = rcfg["center_half_h_ratio"] * height
    boxes = {
        "TL": (0, 0, int(round(cw)), int(round(ch))),
        "TR": (int(round(width - cw)), 0, width, int(round(ch))),
        "BL": (0, int(round(height - ch)), int(round(cw)), height),
        "BR": (int(round(width - cw)), int(round(height - ch)), width, height),
        "C": (int(round(width / 2 - hw)), int(round(height / 2 - hh)),
              int(round(width / 2 + hw)), int(round(height / 2 + hh))),
    }
    return boxes


def box_center(box: Tuple[int, int, int, int]) -> Tuple[float, float]:
    x0, y0, x1, y1 = box
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)


def assign_region(x: float, y: float, width: int, height: int,
                  rcfg: Dict[str, Any]) -> str:
    """按四角/中心 ROI 矩形严格归属；落在五个 ROI 之外返回 ``MID``。

    分区校正报告只统计五个规定区域；``MID`` 颗粒仍参与逐帧/全局边缘统计，
    但不混入角区亮度比与角区残差，避免画面中部颗粒污染暗区结论。
    """
    boxes = region_boxes(width, height, rcfg)
    for name in REGION_NAMES:
        x0, y0, x1, y1 = boxes[name]
        if x0 <= x <= x1 and y0 <= y <= y1:
            return name
    return "MID"


def robust_region_brightness(image: np.ndarray, box: Tuple[int, int, int, int],
                             exclude_mask: np.ndarray | None = None) -> float:
    """区域背景亮度的稳健估计（中位数），可用颗粒掩膜剔除颗粒像素。"""
    x0, y0, x1, y1 = box
    crop = image[y0:y1, x0:x1]
    if crop.size == 0:
        return float("nan")
    if exclude_mask is not None:
        mask_crop = exclude_mask[y0:y1, x0:x1]
        values = crop[~mask_crop]
        if values.size >= 20:
            return float(np.median(values))
    return float(np.median(crop))


def corner_center_ratios(image: np.ndarray, width: int, height: int,
                         rcfg: Dict[str, Any],
                         exclude_mask: np.ndarray | None = None
                         ) -> Dict[str, float]:
    """四个角区域相对中心区域的亮度比（稳健中位数）。"""
    boxes = region_boxes(width, height, rcfg)
    center_level = robust_region_brightness(image, boxes["C"], exclude_mask)
    ratios: Dict[str, float] = {}
    for name in CORNER_NAMES:
        level = robust_region_brightness(image, boxes[name], exclude_mask)
        ratios[name] = float(level / center_level) if center_level > 1e-6 else float("nan")
    ratios["C"] = 1.0
    ratios["corner_mean"] = float(np.mean([ratios[n] for n in CORNER_NAMES]))
    return ratios
