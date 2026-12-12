from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .model import ControlPoint, SketchSpec


CLASS_SEA = 0
CLASS_VEGETATION = 1
CLASS_REVETMENT = 2

CLASS_NAMES = {
    CLASS_SEA: "sea",
    CLASS_VEGETATION: "vegetation",
    CLASS_REVETMENT: "revetment",
}

CLASS_LABEL_ZH = {
    CLASS_SEA: "海侧",
    CLASS_VEGETATION: "陆侧植被",
    CLASS_REVETMENT: "硬质护岸",
}


def normalise_class(value: object) -> int | None:
    text = str(value or "").strip().lower()
    aliases = {
        "0": CLASS_SEA,
        "sea": CLASS_SEA,
        "water": CLASS_SEA,
        "ocean": CLASS_SEA,
        "海": CLASS_SEA,
        "海侧": CLASS_SEA,
        "海水": CLASS_SEA,
        "1": CLASS_VEGETATION,
        "vegetation": CLASS_VEGETATION,
        "land": CLASS_VEGETATION,
        "plant": CLASS_VEGETATION,
        "陆侧植被": CLASS_VEGETATION,
        "植被": CLASS_VEGETATION,
        "陆地": CLASS_VEGETATION,
        "2": CLASS_REVETMENT,
        "revetment": CLASS_REVETMENT,
        "hard": CLASS_REVETMENT,
        "seawall": CLASS_REVETMENT,
        "rock": CLASS_REVETMENT,
        "硬质护岸": CLASS_REVETMENT,
        "护岸": CLASS_REVETMENT,
    }
    return aliases.get(text)


@dataclass
class ShorelineModel:
    """A single world-coordinate shoreline curve.

    The curve is parameterised by x for a top/bottom sea side and by y for a
    left/right sea side.  Every frame, class mask and extension record derives
    from this one curve, so the same world point cannot change semantic class
    between frames by construction.
    """

    points: list[ControlPoint]
    image_width: int
    image_height: int
    sea_side: str = "top"
    revetment_width_px: float = 14.0
    sketch: SketchSpec | None = None

    def __post_init__(self) -> None:
        points = list(self.points)
        if self.sketch and self.sketch.shoreline_extension:
            points = points + list(self.sketch.shoreline_extension)
        if self.sea_side in {"left", "right"}:
            points.sort(key=lambda point: (point.y, point.x))
            self.param = np.asarray([point.y for point in points], dtype=np.float64)
            self.value = np.asarray([point.x for point in points], dtype=np.float64)
        else:
            points.sort(key=lambda point: (point.x, point.y))
            self.param = np.asarray([point.x for point in points], dtype=np.float64)
            self.value = np.asarray([point.y for point in points], dtype=np.float64)

        keep = np.concatenate(([True], np.diff(self.param) > 1e-9))
        self.param = self.param[keep]
        self.value = self.value[keep]
        self.points = points
        self.param_min = float(self.param[0])
        self.param_max = float(self.param[-1])
        if len(self.param) >= 2:
            self.left_slope = float((self.value[1] - self.value[0]) / (self.param[1] - self.param[0]))
            self.right_slope = float((self.value[-1] - self.value[-2]) / (self.param[-1] - self.param[-2]))
        else:
            self.left_slope = self.right_slope = 0.0

    def value_at(self, param: float | np.ndarray) -> np.ndarray:
        array = np.asarray(param, dtype=np.float64)
        flat = array.reshape(-1)
        result = np.interp(flat, self.param, self.value)
        left = flat < self.param_min
        right = flat > self.param_max
        if np.any(left):
            result[left] = self.value[0] + (flat[left] - self.param_min) * self.left_slope
        if np.any(right):
            result[right] = self.value[-1] + (flat[right] - self.param_max) * self.right_slope
        return result.reshape(array.shape)

    def signed_land_distance(self, world_x: np.ndarray, world_y: np.ndarray) -> np.ndarray:
        if self.sea_side in {"left", "right"}:
            line_x = self.value_at(world_y)
            distance = world_x - line_x
            if self.sea_side == "right":
                distance = -distance
            return distance
        line_y = self.value_at(world_x)
        distance = world_y - line_y
        if self.sea_side == "bottom":
            distance = -distance
        return distance

    def class_at(self, world_x: np.ndarray, world_y: np.ndarray) -> np.ndarray:
        distance = self.signed_land_distance(world_x, world_y)
        classes = np.full(distance.shape, CLASS_VEGETATION, dtype=np.uint8)
        classes[distance < 0.0] = CLASS_SEA
        band = (distance >= 0.0) & (distance < self.revetment_width_px)
        classes[band] = CLASS_REVETMENT
        return classes

    def points_in_rect(
        self,
        x0: float,
        y0: float,
        width: int,
        height: int,
        samples: int = 48,
    ) -> list[dict[str, float]]:
        if self.sea_side in {"left", "right"}:
            low = max(y0, self.param_min - 10000.0)
            high = min(y0 + height - 1, self.param_max + 10000.0)
            if high < low:
                return []
            params = np.linspace(low, high, max(2, samples))
            values = self.value_at(params)
            keep = (values >= x0) & (values <= x0 + width - 1)
            return [
                {"x": float(value), "y": float(param)}
                for param, value in zip(params[keep], values[keep])
            ]
        low = max(x0, self.param_min - 10000.0)
        high = min(x0 + width - 1, self.param_max + 10000.0)
        if high < low:
            return []
        params = np.linspace(low, high, max(2, samples))
        values = self.value_at(params)
        keep = (values >= y0) & (values <= y0 + height - 1)
        return [
            {"x": float(param), "y": float(value)}
            for param, value in zip(params[keep], values[keep])
        ]

    def basis_point_ids(self, side: str, limit: int = 3) -> list[str]:
        if side in {"top", "bottom"}:
            ordered = sorted(
                self.points,
                key=lambda point: (point.x if self.sea_side not in {"left", "right"} else point.y),
            )
            return [point.point_id for point in ordered]
        if side in {"left", "top"}:
            ordered = sorted(self.points, key=lambda point: (point.x if self.sea_side not in {"left", "right"} else point.y))
            return [point.point_id for point in ordered[:limit]]
        ordered = sorted(
            self.points,
            key=lambda point: (point.x if self.sea_side not in {"left", "right"} else point.y),
            reverse=True,
        )
        return [point.point_id for point in ordered[:limit]]

    def nearest_point_id(self, world_x: float, world_y: float) -> str:
        if self.sea_side in {"left", "right"}:
            target = world_y
            values = [(abs(point.y - target), point.point_id) for point in self.points]
        else:
            target = world_x
            values = [(abs(point.x - target), point.point_id) for point in self.points]
        values.sort()
        return values[0][1]

    def summary(self) -> dict[str, object]:
        return {
            "parameter_axis": "y" if self.sea_side in {"left", "right"} else "x",
            "sea_side": self.sea_side,
            "revetment_width_px": self.revetment_width_px,
            "control_points": [point.as_dict() for point in self.points],
            "parameter_range": [self.param_min, self.param_max],
            "value_range": [float(self.value.min()), float(self.value.max())],
        }


def polygon_bbox(points: Iterable[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    values = list(points)
    if not values:
        return None
    xs = [value[0] for value in values]
    ys = [value[1] for value in values]
    return (min(xs), min(ys), max(xs), max(ys))
