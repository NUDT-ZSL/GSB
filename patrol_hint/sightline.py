"""Closed-cell supercover ray casting with deterministic degenerate contacts."""

from __future__ import annotations

from dataclasses import dataclass
from math import atan2, degrees, hypot
from typing import Iterable

import numpy as np

from .models import Direction, Point, VisionConfig


EPSILON = 1e-9


@dataclass(frozen=True)
class RayCell:
    position: Point
    enter: float
    exit: float
    contact: str


class SightlineModel:
    """Reusable sightline evaluator for one level's blocker grid."""

    def __init__(
        self,
        width: int,
        height: int,
        blockers: Iterable[Point],
        vision: VisionConfig,
    ) -> None:
        self.width = width
        self.height = height
        self.vision = vision
        self.blocker_mask = np.zeros((height, width), dtype=np.bool_)
        for x, y in blockers:
            if 0 <= x < width and 0 <= y < height:
                self.blocker_mask[y, x] = True

    def is_blocker(self, point: Point) -> bool:
        x, y = point
        return bool(self.blocker_mask[y, x])

    def evaluate(
        self,
        origin: Point,
        target: Point,
        direction: Direction | None,
    ) -> dict:
        if origin == target:
            return {
                "visible": True,
                "reason": "SAME_CELL",
                "reason_code": "SAME_CELL",
                "blocker": None,
                "obstruction": None,
                "blocking_cell": None,
                "degenerate": "same_cell",
                "degenerate_type": "same_cell",
                "distance": 0.0,
                "direction_delta_degrees": 0.0,
                "ray": [dict(position=list(origin), contact="same_cell")],
            }

        dx = target[0] - origin[0]
        dy = target[1] - origin[1]
        distance = hypot(dx, dy)
        fov_delta: float | None = None
        if distance > self.vision.range_cells + EPSILON:
            return _non_ray_result(
                visible=False,
                reason="OUT_OF_RANGE",
                degenerate="range_limit",
                distance=distance,
                fov_delta=fov_delta,
                origin=origin,
            )

        if direction is not None and self.vision.half_angle_degrees < 180.0 - EPSILON:
            target_angle = degrees(atan2(dy, dx))
            fov_delta = _angle_delta(target_angle, direction.angle_degrees)
            if abs(fov_delta) > self.vision.half_angle_degrees + EPSILON:
                return _non_ray_result(
                    visible=False,
                    reason="OUT_OF_FOV",
                    degenerate="outside_fov",
                    distance=distance,
                    fov_delta=fov_delta,
                    origin=origin,
                )

        ray = trace_closed_supercover(origin, target)
        traversed: list[dict] = []
        first_blocker: RayCell | None = None
        first_blocker_allowed: bool = False
        for ray_cell in ray:
            if ray_cell.position == origin:
                continue
            blocked = self.is_blocker(ray_cell.position)
            blocks_ray = blocked and _contact_blocks(ray_cell.contact, self.vision)
            traversed.append(
                {
                    "position": list(ray_cell.position),
                    "contact": ray_cell.contact,
                    "blocked": blocked,
                    "blocks_ray": blocks_ray,
                }
            )
            if first_blocker is None and blocks_ray:
                first_blocker = ray_cell
                first_blocker_allowed = True

        if first_blocker is not None and first_blocker_allowed:
            reason = (
                "TARGET_BLOCKED" if first_blocker.position == target else "OBSTRUCTED"
            )
            degenerate = (
                first_blocker.contact
                if first_blocker.contact in {"corner_touch", "edge_touch"}
                else None
            )
            return {
                "visible": False,
                "reason": reason,
                "reason_code": reason,
                "blocker": list(first_blocker.position),
                "obstruction": list(first_blocker.position),
                "blocking_cell": list(first_blocker.position),
                "degenerate": degenerate,
                "degenerate_type": degenerate,
                "distance": _round(distance),
                "direction_delta_degrees": None
                if fov_delta is None
                else _round(fov_delta),
                "ray": traversed,
            }

        return {
            "visible": True,
            "reason": "CLEAR",
            "reason_code": "CLEAR",
            "blocker": None,
            "obstruction": None,
            "blocking_cell": None,
            "degenerate": None,
            "degenerate_type": None,
            "distance": _round(distance),
            "direction_delta_degrees": None if fov_delta is None else _round(fov_delta),
            "ray": traversed,
        }


def compute_visibility(
    origin: Point,
    target: Point,
    direction: Direction | None,
    width: int,
    height: int,
    blockers: Iterable[Point],
    vision: VisionConfig | None = None,
) -> dict:
    """Convenience wrapper; use :class:`SightlineModel` for a level-wide cache."""

    return SightlineModel(width, height, blockers, vision or VisionConfig()).evaluate(
        origin,
        target,
        direction,
    )


def trace_closed_supercover(origin: Point, target: Point) -> list[RayCell]:
    """Return every closed grid cell touched by the center-to-center segment.

    Cells that are only touched at one corner or edge are retained and labelled
    ``corner_touch`` / ``edge_touch``. Ordering is by entry parameter, then y,
    then x, making the result deterministic in degenerate cases.
    """

    px, py = origin[0] + 0.5, origin[1] + 0.5
    qx, qy = target[0] + 0.5, target[1] + 0.5
    dx, dy = qx - px, qy - py
    min_x, max_x = min(origin[0], target[0]), max(origin[0], target[0])
    min_y, max_y = min(origin[1], target[1]), max(origin[1], target[1])

    cells: list[RayCell] = []
    for y in range(min_y, max_y + 1):
        for x in range(min_x, max_x + 1):
            clipped = _clip_segment_to_cell(px, py, dx, dy, x, y)
            if clipped is None:
                continue
            enter, exit_ = clipped
            length = exit_ - enter
            if length <= EPSILON:
                point_x = px + enter * dx
                point_y = py + enter * dy
                x_on_edge = _near_int(point_x)
                y_on_edge = _near_int(point_y)
                if x_on_edge and y_on_edge:
                    contact = "corner_touch"
                elif x_on_edge or y_on_edge:
                    contact = "edge_touch"
                else:
                    contact = "point_touch"
            else:
                contact = "cross"
            cells.append(
                RayCell(
                    position=(x, y),
                    enter=max(0.0, min(1.0, enter)),
                    exit=max(0.0, min(1.0, exit_)),
                    contact=contact,
                )
            )

    cells.sort(key=lambda cell: (_q(cell.enter), _q(cell.exit), cell.position[1], cell.position[0]))
    return cells


def _clip_segment_to_cell(
    px: float,
    py: float,
    dx: float,
    dy: float,
    cell_x: int,
    cell_y: int,
) -> tuple[float, float] | None:
    t_min = 0.0
    t_max = 1.0

    if abs(dx) <= EPSILON:
        if px < cell_x - EPSILON or px > cell_x + 1 + EPSILON:
            return None
    else:
        a = (cell_x - px) / dx
        b = (cell_x + 1 - px) / dx
        entry, exit_ = (a, b) if a <= b else (b, a)
        t_min = max(t_min, entry)
        t_max = min(t_max, exit_)
        if t_min > t_max + EPSILON:
            return None

    if abs(dy) <= EPSILON:
        if py < cell_y - EPSILON or py > cell_y + 1 + EPSILON:
            return None
    else:
        a = (cell_y - py) / dy
        b = (cell_y + 1 - py) / dy
        entry, exit_ = (a, b) if a <= b else (b, a)
        t_min = max(t_min, entry)
        t_max = min(t_max, exit_)
        if t_min > t_max + EPSILON:
            return None

    if t_max < -EPSILON or t_min > 1 + EPSILON:
        return None
    return max(0.0, t_min), min(1.0, t_max)


def _contact_blocks(contact: str, vision: VisionConfig) -> bool:
    if contact == "cross":
        return True
    if contact == "corner_touch":
        return vision.corner_touch_blocks
    if contact == "edge_touch":
        return vision.edge_touch_blocks
    return True


def _non_ray_result(
    visible: bool,
    reason: str,
    degenerate: str,
    distance: float,
    fov_delta: float | None,
    origin: Point,
) -> dict:
    return {
        "visible": visible,
        "reason": reason,
        "reason_code": reason,
        "blocker": None,
        "obstruction": None,
        "blocking_cell": None,
        "degenerate": degenerate,
        "degenerate_type": degenerate,
        "distance": _round(distance),
        "direction_delta_degrees": None if fov_delta is None else _round(fov_delta),
        "ray": [dict(position=list(origin), contact="origin")],
    }


def _angle_delta(first: float, second: float) -> float:
    return ((first - second + 180.0) % 360.0) - 180.0


def _near_int(value: float) -> bool:
    return abs(value - round(value)) <= 1e-8


def _q(value: float) -> float:
    return round(value, 12)


def _round(value: float) -> float:
    return round(float(value), 6)
