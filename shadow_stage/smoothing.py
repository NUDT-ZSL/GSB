"""Time-aware line-of-sight smoothing for detailed cell paths."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .geometry import Cell, raster_line_cells
from .model import DynamicObstacle, Level, PathPoint, StaticObstacle
from .obstacles import ObstacleTimeline, static_obstacle_at


@dataclass(frozen=True)
class SegmentCollision:
    cell: Cell
    time: int
    static_obstacles: tuple[StaticObstacle, ...]
    dynamic_pieces: tuple[DynamicObstacle, ...]


def _sample_times(start_time: int, end_time: int, count: int) -> list[int]:
    if count <= 1 or end_time <= start_time:
        return [start_time for _ in range(max(1, count))]
    duration = end_time - start_time
    return [
        start_time + int(round(duration * index / (count - 1)))
        for index in range(count)
    ]


def segment_collisions(
    level: Level,
    timeline: ObstacleTimeline,
    start: PathPoint,
    end: PathPoint,
) -> tuple[SegmentCollision, ...]:
    cells = raster_line_cells(start.cell, end.cell, protect_corners=True)
    times = _sample_times(start.time, end.time, len(cells))
    collisions: list[SegmentCollision] = []

    for cell, time in zip(cells, times):
        if not level.in_bounds(cell):
            collisions.append(SegmentCollision(cell, time, (), ()))
            continue
        node = level.index.fine_nodes[cell]
        if not node.passable:
            collisions.append(
                SegmentCollision(
                    cell=cell,
                    time=time,
                    static_obstacles=static_obstacle_at(level, cell),
                    dynamic_pieces=(),
                )
            )
            continue
        dynamic_pieces = timeline.blocking_pieces(cell, time)
        if dynamic_pieces:
            collisions.append(
                SegmentCollision(cell, time, (), tuple(dynamic_pieces))
            )
    return tuple(collisions)


def segment_is_clear(
    level: Level,
    timeline: ObstacleTimeline,
    start: PathPoint,
    end: PathPoint,
) -> bool:
    return not segment_collisions(level, timeline, start, end)


def observed_region_sequence(
    level: Level, points: Sequence[PathPoint]
) -> tuple[int, ...]:
    sequence: list[int] = []
    for start, end in zip(points, points[1:]):
        for cell in raster_line_cells(start.cell, end.cell, protect_corners=True):
            region_id = level.index.fine_nodes[cell].region_id
            if not sequence or sequence[-1] != region_id:
                sequence.append(region_id)
    if not sequence and points:
        sequence.append(points[0].region_id)
    return tuple(sequence)


def smooth_path(
    level: Level,
    timeline: ObstacleTimeline,
    points: Sequence[PathPoint],
) -> tuple[tuple[PathPoint, ...], tuple[int, ...]]:
    """Greedily merge visible path points while preserving checkpoint times."""

    if len(points) <= 2:
        return tuple(points), observed_region_sequence(level, points)

    smoothed: list[PathPoint] = [points[0]]
    index = 0
    total = len(points)
    while index < total - 1:
        chosen = index + 1
        for candidate in range(total - 1, index, -1):
            if segment_is_clear(level, timeline, points[index], points[candidate]):
                chosen = candidate
                break
        smoothed.append(points[chosen])
        index = chosen
    return tuple(smoothed), observed_region_sequence(level, smoothed)

