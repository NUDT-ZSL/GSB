"""矩形几何运算：交并比、重叠面积、外接框与掩码转框。

矩形统一用 ``Rect(x, y, w, h)`` 表示，坐标为包含式左上角起点，
宽高为整数像素；空框用 ``Rect.empty()`` 表示。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @staticmethod
    def empty() -> "Rect":
        return Rect(0, 0, 0, 0)

    @property
    def is_empty(self) -> bool:
        return self.w <= 0 or self.h <= 0

    @property
    def x2(self) -> int:
        """排他式右边界。"""
        return self.x + self.w

    @property
    def y2(self) -> int:
        """排他式下边界。"""
        return self.y + self.h

    @property
    def area(self) -> int:
        if self.is_empty:
            return 0
        return self.w * self.h

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2.0, self.y + self.h / 2.0

    def clipped(self, width: int, height: int) -> "Rect":
        """裁剪到画面范围内；无交集时返回空框。"""
        x = max(0, self.x)
        y = max(0, self.y)
        x2 = min(width, self.x2)
        y2 = min(height, self.y2)
        if x2 <= x or y2 <= y:
            return Rect.empty()
        return Rect(x, y, x2 - x, y2 - y)

    def to_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @staticmethod
    def from_dict(data: dict) -> "Rect":
        return Rect(int(data["x"]), int(data["y"]), int(data["w"]), int(data["h"]))


def intersection(a: Rect, b: Rect) -> Rect:
    if a.is_empty or b.is_empty:
        return Rect.empty()
    x = max(a.x, b.x)
    y = max(a.y, b.y)
    x2 = min(a.x2, b.x2)
    y2 = min(a.y2, b.y2)
    if x2 <= x or y2 <= y:
        return Rect.empty()
    return Rect(x, y, x2 - x, y2 - y)


def intersection_area(a: Rect, b: Rect) -> int:
    return intersection(a, b).area


def union_area(a: Rect, b: Rect) -> int:
    return a.area + b.area - intersection_area(a, b)


def iou(a: Rect, b: Rect) -> float:
    """交并比；双方均为空时定义为 1.0，单方为空定义为 0.0。"""
    if a.is_empty and b.is_empty:
        return 1.0
    if a.is_empty or b.is_empty:
        return 0.0
    union = union_area(a, b)
    if union == 0:
        return 0.0
    return intersection_area(a, b) / union


def union_bbox(rects) -> Rect:
    """若干矩形的并集外接框。"""
    valid = [r for r in rects if not r.is_empty]
    if not valid:
        return Rect.empty()
    x = min(r.x for r in valid)
    y = min(r.y for r in valid)
    x2 = max(r.x2 for r in valid)
    y2 = max(r.y2 for r in valid)
    return Rect(x, y, x2 - x, y2 - y)


def bbox_from_mask(mask: np.ndarray) -> Rect:
    """布尔前景掩码的外接矩形；无前景时返回空框。"""
    if mask is None or mask.size == 0 or not mask.any():
        return Rect.empty()
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    return Rect(
        int(cols[0]),
        int(rows[0]),
        int(cols[-1] - cols[0] + 1),
        int(rows[-1] - rows[0] + 1),
    )


def center_displacement(a: Rect, b: Rect) -> float:
    """两个矩形中心点之间的像素位移；任一为空时返回 0.0。"""
    if a.is_empty or b.is_empty:
        return 0.0
    ax, ay = a.center
    bx, by = b.center
    return float(np.hypot(ax - bx, ay - by))
