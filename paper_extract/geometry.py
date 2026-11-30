"""Bounding-box helpers used by detection and reporting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class BBox:
    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError(f"invalid bbox: {self.as_list()}")

    @classmethod
    def from_value(cls, value: Sequence[float] | dict) -> "BBox":
        if isinstance(value, dict):
            if "x0" in value:
                return cls(float(value["x0"]), float(value["y0"]), float(value["x1"]), float(value["y1"]))
            if "left" in value:
                return cls(
                    float(value["left"]),
                    float(value["top"]),
                    float(value["right"]),
                    float(value["bottom"]),
                )
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            raise ValueError("bbox must be [x0, y0, x1, y1]")
        x0, y0, x1, y1 = (float(item) for item in value)
        return cls(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2.0, (self.y0 + self.y1) / 2.0)

    @property
    def aspect_ratio(self) -> float:
        return self.width / self.height if self.height > 0 else float("inf")

    def as_list(self, ndigits: int | None = None) -> list[float]:
        values = [self.x0, self.y0, self.x1, self.y1]
        if ndigits is not None:
            values = [round(value, ndigits) for value in values]
            if all(float(value).is_integer() for value in values):
                return [int(value) for value in values]
        return values

    def intersect(self, other: "BBox") -> "BBox | None":
        x0, y0 = max(self.x0, other.x0), max(self.y0, other.y0)
        x1, y1 = min(self.x1, other.x1), min(self.y1, other.y1)
        if x1 <= x0 or y1 <= y0:
            return None
        return BBox(x0, y0, x1, y1)

    def union(self, other: "BBox") -> "BBox":
        return BBox(min(self.x0, other.x0), min(self.y0, other.y0), max(self.x1, other.x1), max(self.y1, other.y1))

    def expand(self, amount: float) -> "BBox":
        return BBox(self.x0 - amount, self.y0 - amount, self.x1 + amount, self.y1 + amount)

    def clip(self, width: int, height: int) -> "BBox":
        return BBox(
            max(0.0, min(float(width), self.x0)),
            max(0.0, min(float(height), self.y0)),
            max(0.0, min(float(width), self.x1)),
            max(0.0, min(float(height), self.y1)),
        )

    def union_of(boxes: Iterable["BBox"]) -> "BBox | None":
        result: BBox | None = None
        for box in boxes:
            result = box if result is None else result.union(box)
        return result


def iou(a: BBox, b: BBox) -> float:
    inter = a.intersect(b)
    if inter is None:
        return 0.0
    union_area = a.area + b.area - inter.area
    return inter.area / union_area if union_area > 0 else 0.0


def overlap_ratio(a: BBox, b: BBox, *, denominator: str = "min") -> float:
    inter = a.intersect(b)
    if inter is None:
        return 0.0
    denom = min(a.area, b.area) if denominator == "min" else max(a.area, b.area)
    return inter.area / denom if denom > 0 else 0.0


def interval_overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def interval_overlap_ratio(a0: float, a1: float, b0: float, b1: float) -> float:
    denom = max(0.0, min(a1 - a0, b1 - b0))
    return interval_overlap(a0, a1, b0, b1) / denom if denom > 0 else 0.0


def normalized_widths(boundaries: Sequence[float]) -> list[float]:
    if len(boundaries) < 2:
        return []
    total = float(boundaries[-1] - boundaries[0])
    if total <= 0:
        return []
    return [(boundaries[index + 1] - boundaries[index]) / total for index in range(len(boundaries) - 1)]

