"""掩码与样本加载校验：掩码取值只允许 缺失(1) 与 模糊(2) 两类（0 为有效像素）。"""

from __future__ import annotations

import numpy as np

from .errors import MaskError

MASK_OK = 0
MASK_MISSING = 1
MASK_BLUR = 2
ALLOWED_MASK_VALUES = (MASK_OK, MASK_MISSING, MASK_BLUR)


def validate_mask(mask: np.ndarray, expected_shape, segment: int) -> None:
    """校验掩码尺寸与取值，失败抛出 E_MASK 并指出分段与首个异常坐标。"""
    if mask.shape != tuple(expected_shape):
        raise MaskError(
            f"掩码尺寸不一致: 期望{tuple(expected_shape)} 实际{mask.shape}",
            segment=segment,
            coord=None,
        )
    bad = ~np.isin(mask, ALLOWED_MASK_VALUES)
    if bad.any():
        ys, xs = np.nonzero(bad)
        raise MaskError(
            f"掩码含非法取值 {int(mask[ys[0], xs[0]])}（只允许 0/1/2）",
            segment=segment,
            coord=(int(ys[0]), int(xs[0])),
        )


def validate_interval(y0: int, y1: int, height: int, segment: int) -> None:
    """缺失段区间越界或倒置时返回 E_MASK 并指出分段与坐标。"""
    if not (0 <= y0 < y1 <= height):
        raise MaskError(
            f"缺失段区间越界: [{y0}, {y1}) 超出高度 {height}",
            segment=segment,
            coord=(int(y0), int(y1)),
        )


def validate_blur_region(rect, width: int, height: int, segment: int) -> None:
    y0, y1, x0, x1 = rect
    if not (0 <= y0 < y1 <= height and 0 <= x0 < x1 <= width):
        raise MaskError(
            f"模糊区域越界: 行[{y0},{y1}) 列[{x0},{x1}) 超出 {height}x{width}",
            segment=segment,
            coord=(int(y0), int(x0)),
        )


def mask_row_bands(mask: np.ndarray):
    """把掩码按行聚合为连续条带 [(y0, y1), ...]。"""
    rows = np.nonzero((mask > 0).any(axis=1))[0]
    if rows.size == 0:
        return []
    bands = []
    start = prev = int(rows[0])
    for r in rows[1:]:
        r = int(r)
        if r != prev + 1:
            bands.append((start, prev + 1))
            start = r
        prev = r
    bands.append((start, prev + 1))
    return bands
