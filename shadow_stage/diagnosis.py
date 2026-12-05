"""Blockage attribution using the same region index and source ids."""

from __future__ import annotations

from collections import deque
from typing import Iterable, Sequence

from .geometry import BBox, Cell
from .model import Attribution, DynamicObstacle, Level, PathPoint, StaticObstacle
from .obstacles import ObstacleTimeline
from .pathfinding import RouteAttempt
from .smoothing import SegmentCollision, segment_collisions


def shortest_static_path(
    level: Level,
    start: Cell,
    goal: Cell,
    allowed_regions: Iterable[int] | None = None,
) -> tuple[Cell, ...] | None:
    """BFS reference path ignoring dynamic obstacles.

    This is used only for explanation; route selection still goes through the
    hierarchical router.
    """

    start_node = level.index.fine_nodes.get(start)
    goal_node = level.index.fine_nodes.get(goal)
    if start_node is None or goal_node is None:
        return None
    if not start_node.passable or not goal_node.passable:
        return None
    allowed = frozenset(allowed_regions) if allowed_regions is not None else None
    if allowed is not None and (
        start_node.region_id not in allowed or goal_node.region_id not in allowed
    ):
        return None

    queue: deque[Cell] = deque([start])
    parent: dict[Cell, Cell] = {}
    seen = {start}
    while queue:
        cell = queue.popleft()
        if cell == goal:
            path = [cell]
            cursor = cell
            while cursor != start:
                cursor = parent[cursor]
                path.append(cursor)
            path.reverse()
            return tuple(path)
        for neighbor in level.index.fine_nodes[cell].neighbors:
            if neighbor in seen:
                continue
            node = level.index.fine_nodes[neighbor]
            if not node.passable:
                continue
            if allowed is not None and node.region_id not in allowed:
                continue
            seen.add(neighbor)
            parent[neighbor] = cell
            queue.append(neighbor)
    return None


def _static_component(level: Level, start: Cell) -> set[Cell]:
    if not level.index.statically_passable(start):
        return set()
    seen = {start}
    queue: deque[Cell] = deque([start])
    while queue:
        cell = queue.popleft()
        for neighbor in level.index.fine_nodes[cell].neighbors:
            if neighbor in seen or not level.index.statically_passable(neighbor):
                continue
            seen.add(neighbor)
            queue.append(neighbor)
    return seen


def _nearest_point_index(raw_points: Sequence[PathPoint], cell: Cell, fallback: int) -> int:
    best_index = fallback
    best_distance = 1 << 60
    for index, point in enumerate(raw_points):
        distance = abs(point.x - cell[0]) + abs(point.y - cell[1])
        if distance < best_distance:
            best_distance = distance
            best_index = index
    return best_index


def _dynamic_attribution(
    piece: DynamicObstacle,
    segment_start: int,
    segment_end: int,
    classification: str,
    message: str,
    *,
    triggers_replan: bool = False,
) -> Attribution:
    return Attribution(
        source_id=piece.source_id,
        obstacle_id=piece.obstacle_id,
        kind=piece.kind,
        region_id=piece.region_id,
        active_start=piece.start,
        active_end=piece.end,
        segment_start=segment_start,
        segment_end=segment_end,
        classification=classification,
        message=message,
        bbox=piece.bbox,
        triggers_replan=triggers_replan,
    )


def _static_attribution(
    obstacle: StaticObstacle,
    region_id: int,
    segment_start: int,
    segment_end: int,
    classification: str,
    message: str,
    *,
    timeline_end: int,
) -> Attribution:
    return Attribution(
        source_id=obstacle.source_id,
        obstacle_id=f"{obstacle.source_id}:static",
        kind=obstacle.kind,
        region_id=region_id,
        active_start=0,
        active_end=timeline_end,
        segment_start=segment_start,
        segment_end=segment_end,
        classification=classification,
        message=message,
        bbox=obstacle.bbox,
    )


def _sort_attributions(items: Iterable[Attribution]) -> tuple[Attribution, ...]:
    return tuple(
        sorted(
            items,
            key=lambda item: (
                item.segment_start,
                item.segment_end,
                item.source_id,
                item.region_id,
                item.active_start,
                item.active_end,
                item.obstacle_id,
            ),
        )
    )


def diagnose_route_failure(
    level: Level,
    timeline: ObstacleTimeline,
    attempt: RouteAttempt,
    start: Cell,
    goal: Cell,
    start_time: int,
) -> tuple[Attribution, ...]:
    if attempt.reason == "target_unwalkable":
        if not level.in_bounds(goal):
            return (
                Attribution(
                    source_id="STAGE_BOUNDS",
                    obstacle_id="STAGE_BOUNDS",
                    kind="bounds",
                    region_id=-1,
                    active_start=0,
                    active_end=level.timeline_end,
                    segment_start=0,
                    segment_end=0,
                    classification="target_unwalkable",
                    message=f"target {goal} is outside the stage bounds",
                    bbox=BBox(goal[0], goal[1], goal[0], goal[1]),
                ),
            )
        wall_pieces = [
            obstacle
            for obstacle in level.static_obstacles
            if goal in obstacle.cells
        ]
        return _sort_attributions(
            _static_attribution(
                obstacle,
                level.region_map.get(goal, -1),
                0,
                0,
                "target_unwalkable",
                f"static obstacle {obstacle.source_id} occupies target {goal}",
                timeline_end=level.timeline_end,
            )
            for obstacle in wall_pieces
        )

    if attempt.reason == "start_unwalkable":
        wall_pieces = [
            obstacle
            for obstacle in level.static_obstacles
            if start in obstacle.cells
        ]
        return _sort_attributions(
            _static_attribution(
                obstacle,
                level.region_map.get(start, -1),
                0,
                0,
                "start_unwalkable",
                f"start {start} is occupied by static obstacle {obstacle.source_id}",
                timeline_end=level.timeline_end,
            )
            for obstacle in wall_pieces
        )

    if attempt.reason == "start_blocked":
        pieces = timeline.blocking_pieces(start, start_time)
        return _sort_attributions(
            _dynamic_attribution(
                piece,
                start_time,
                start_time,
                "path_fully_truncated",
                (
                    f"source {piece.source_id} blocks the start cell {start} "
                    f"at logical time {start_time}"
                ),
            )
            for piece in pieces
        )

    if attempt.reason == "coarse_unreachable":
        component = _static_component(level, start)
        wall_pieces: list[StaticObstacle] = []
        for wall in level.static_obstacles:
            if any(
                neighbor in component
                for cell in wall.cells
                for neighbor in level.index.fine_nodes[cell].neighbors
                if level.in_bounds(neighbor)
            ):
                wall_pieces.append(wall)
        if not wall_pieces:
            wall_pieces = [
                wall for wall in level.static_obstacles if level.region_map.get(goal) in wall.region_ids
            ]
        return _sort_attributions(
            _static_attribution(
                wall,
                wall.region_ids[0] if wall.region_ids else -1,
                0,
                0,
                "path_fully_truncated",
                (
                    f"static wall {wall.source_id} closes the region path "
                    f"before a fine search could start"
                ),
                timeline_end=level.timeline_end,
            )
            for wall in wall_pieces
        )

    # A fine failure: walk a dynamic-free reference route and record every
    # concrete source piece active where that route would have arrived.
    allowed = attempt.region_sequence or None
    reference = shortest_static_path(level, start, goal, allowed)
    if reference is None:
        reference = shortest_static_path(level, start, goal)

    collisions: list[tuple[int, int, SegmentCollision]] = []
    if reference is not None:
        points = [
            PathPoint(
                cell[0],
                cell[1],
                start_time + index,
                level.region_map[cell],
            )
            for index, cell in enumerate(reference)
        ]
        for index in range(len(points) - 1):
            for collision in segment_collisions(
                level, timeline, points[index], points[index + 1]
            ):
                collisions.append((index, index + 1, collision))
        if not collisions and points:
            piece = timeline.blocking_pieces(points[-1].cell, points[-1].time)
            if piece:
                collisions.append(
                    (
                        len(points) - 1,
                        len(points) - 1,
                        SegmentCollision(points[-1].cell, points[-1].time, (), tuple(piece)),
                    )
                )

    grouped: dict[str, tuple[DynamicObstacle, int, int]] = {}
    for start_index, end_index, collision in collisions:
        for piece in collision.dynamic_pieces:
            existing = grouped.get(piece.obstacle_id)
            if existing is None:
                grouped[piece.obstacle_id] = (piece, start_index, end_index)
            else:
                grouped[piece.obstacle_id] = (
                    piece,
                    min(existing[1], start_index),
                    max(existing[2], end_index),
                )

    if not grouped and attempt.failure_cell is not None:
        for piece in timeline.pieces_for_cell(attempt.failure_cell):
            grouped[piece.obstacle_id] = (piece, 0, 0)

    raw_fallback = max(0, len(attempt.raw_points) - 1)
    result: list[Attribution] = []
    for piece, segment_start, segment_end in grouped.values():
        result.append(
            _dynamic_attribution(
                piece,
                segment_start,
                segment_end,
                "path_fully_truncated",
                (
                    f"source {piece.source_id} in R{piece.region_id} is active "
                    f"[{piece.start}, {piece.end}] and truncates the reference route"
                ),
            )
        )
    if result:
        return _sort_attributions(result)

    # Last-resort deterministic context: pieces overlapping the regions that
    # the coarse layer attempted during the projected travel window.
    projected_end = start_time + (
        len(reference) - 1 if reference is not None else raw_fallback
    )
    regions = set(attempt.region_sequence)
    contextual = [
        piece
        for piece in timeline.overlaps_interval(start_time, max(start_time, projected_end))
        if piece.region_id in regions
    ]
    return _sort_attributions(
        _dynamic_attribution(
            piece,
            0,
            max(raw_fallback, 0),
            "path_fully_truncated",
            (
                f"source {piece.source_id} is active in R{piece.region_id} "
                f"[{piece.start}, {piece.end}] over the failed route window"
            ),
        )
        for piece in contextual
    )


def detour_attributions(
    level: Level,
    timeline: ObstacleTimeline,
    start: Cell,
    goal: Cell,
    start_time: int,
    classification: str = "local_detour",
) -> tuple[Attribution, ...]:
    reference = shortest_static_path(level, start, goal)
    if reference is None:
        return ()
    points = [
        PathPoint(cell[0], cell[1], start_time + index, level.region_map[cell])
        for index, cell in enumerate(reference)
    ]
    grouped: dict[str, tuple[DynamicObstacle, int, int]] = {}
    for index in range(len(points) - 1):
        for collision in segment_collisions(
            level, timeline, points[index], points[index + 1]
        ):
            for piece in collision.dynamic_pieces:
                existing = grouped.get(piece.obstacle_id)
                if existing is None:
                    grouped[piece.obstacle_id] = (piece, index, index + 1)
                else:
                    grouped[piece.obstacle_id] = (
                        piece,
                        min(existing[1], index),
                        max(existing[2], index + 1),
                    )
    return _sort_attributions(
        _dynamic_attribution(
            piece,
            segment_start,
            segment_end,
            classification,
            (
                f"source {piece.source_id} in R{piece.region_id} is active "
                f"[{piece.start}, {piece.end}]; the static direct route is "
                f"replaced by a detour"
            ),
        )
        for piece, segment_start, segment_end in grouped.values()
    )

