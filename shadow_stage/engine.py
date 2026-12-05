"""High-level planning and local replanning orchestration."""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable, Sequence

from .diagnosis import (
    detour_attributions,
    diagnose_route_failure,
)
from .geometry import BBox, Cell, raster_line_cells
from .model import (
    Attribution,
    DynamicObstacle,
    Level,
    Mission,
    PathPoint,
    PathResult,
    ReplanDiff,
    ReplanResult,
    RouteStats,
)
from .obstacles import ObstacleTimeline
from .pathfinding import HierarchicalRouter, RouteAttempt
from .smoothing import observed_region_sequence, segment_collisions, smooth_path


def _unique_pieces(pieces: Iterable[DynamicObstacle]) -> tuple[DynamicObstacle, ...]:
    unique: dict[str, DynamicObstacle] = {}
    for piece in pieces:
        unique.setdefault(piece.obstacle_id, piece)
    return tuple(unique[key] for key in sorted(unique))


def _classification_for_failure(reason: str | None) -> str:
    if reason == "target_unwalkable":
        return "target_unwalkable"
    if reason == "start_unwalkable":
        return "start_unwalkable"
    return "path_fully_truncated"


class StageEngine:
    """Planner bound to one immutable level and one dynamic timeline."""

    def __init__(
        self,
        level: Level,
        timeline: ObstacleTimeline | None = None,
    ) -> None:
        self.level = level
        self.timeline = timeline if timeline is not None else ObstacleTimeline.from_level(level)
        self.router = HierarchicalRouter(level, self.timeline)

    def with_timeline(self, timeline: ObstacleTimeline) -> "StageEngine":
        return StageEngine(self.level, timeline)

    def plan(
        self,
        start: Cell,
        goal: Cell,
        start_time: int = 0,
        task_id: str = "T1",
        *,
        allowed_cells: frozenset[Cell] | None = None,
    ) -> PathResult:
        attempt = self.router.route(
            start,
            goal,
            start_time,
            allowed_cells=allowed_cells,
        )
        stats = RouteStats(
            coarse_expansions=attempt.coarse_expansions,
            fine_expansions=attempt.fine_expansions,
            coarse_failed=attempt.reason == "coarse_unreachable",
            fine_segments=attempt.fine_segments,
        )

        if attempt.status != "reachable":
            classification = _classification_for_failure(attempt.reason)
            attributions = diagnose_route_failure(
                self.level,
                self.timeline,
                attempt,
                start,
                goal,
                start_time,
            )
            return PathResult(
                task_id=task_id,
                status="unreachable",
                classification=classification,
                start=start,
                goal=goal,
                start_time=start_time,
                points=(),
                raw_points=attempt.raw_points,
                region_sequence=attempt.region_sequence,
                smoothed_region_sequence=attempt.raw_region_sequence,
                stats=stats,
                attributions=attributions,
                message=attempt.message,
            )

        points, smoothed_regions = smooth_path(
            self.level, self.timeline, attempt.raw_points
        )
        detour_reasons = detour_attributions(
            self.level,
            self.timeline,
            start,
            goal,
            start_time,
            classification="local_detour",
        )
        classification = "local_detour" if detour_reasons else "clear"
        return PathResult(
            task_id=task_id,
            status="reachable",
            classification=classification,
            start=start,
            goal=goal,
            start_time=start_time,
            points=points,
            raw_points=attempt.raw_points,
            region_sequence=attempt.region_sequence,
            smoothed_region_sequence=smoothed_regions,
            stats=stats,
            attributions=detour_reasons,
            message=(
                "path avoids one or more time-active dynamic obstacles"
                if detour_reasons
                else ""
            ),
        )

    def plan_mission(
        self, mission: Mission, *, start_time: int | None = None
    ) -> PathResult:
        return self.plan(
            mission.start,
            mission.goal,
            mission.start_time if start_time is None else start_time,
            mission.task_id,
        )

    def replan(
        self,
        old_path: PathResult,
        inserted_pieces: Iterable[DynamicObstacle],
    ) -> ReplanResult:
        inserted = _unique_pieces(inserted_pieces)
        inserted_by_id = {piece.obstacle_id: piece for piece in inserted}
        new_timeline = self.timeline.with_pieces(inserted)
        new_router = HierarchicalRouter(self.level, new_timeline)

        if not old_path.reachable or not old_path.points:
            empty_diff = ReplanDiff(
                affected_start=-1,
                affected_end=-1,
                prefix_unchanged=0,
                suffix_unchanged=0,
                removed_points=(),
                added_points=(),
                trigger_source_ids=tuple(sorted({p.source_id for p in inserted}))
                if inserted
                else (),
                trigger_obstacle_ids=tuple(sorted(inserted_by_id)),
            )
            return ReplanResult(
                status="not_applicable",
                classification=old_path.classification,
                path=old_path,
                diff=empty_diff,
                attributions=old_path.attributions,
                message="the baseline path is unreachable; insert the event into the timeline instead",
            )

        affected_start, affected_end, affected_pieces = self._affected_range(
            old_path.points, inserted, new_timeline
        )
        trigger_ids = tuple(sorted({piece.obstacle_id for piece in affected_pieces}))
        trigger_sources = tuple(sorted({piece.source_id for piece in affected_pieces}))

        if (
            affected_start is None
            or affected_end is None
            or not affected_pieces
        ):
            diff = ReplanDiff(
                affected_start=-1,
                affected_end=-1,
                prefix_unchanged=len(old_path.points),
                suffix_unchanged=0,
                removed_points=(),
                added_points=(),
                trigger_source_ids=(),
                trigger_obstacle_ids=(),
            )
            return ReplanResult(
                status="unaffected",
                classification=old_path.classification,
                path=old_path,
                diff=diff,
                attributions=(),
                message="the inserted obstacle does not intersect the scheduled path",
            )

        left_index = max(0, affected_start - 1)
        right_index = min(len(old_path.points) - 1, affected_end + 1)
        left_point = old_path.points[left_index]
        right_point = old_path.points[right_index]

        anchors_ok = self._anchor_is_open(left_point, new_timeline) and self._anchor_is_open(
            right_point, new_timeline
        )
        if not anchors_ok:
            failure_attributions = self._trigger_attributions(
                affected_pieces,
                affected_start,
                affected_end,
                new_timeline,
                classification="path_fully_truncated",
            )
            return self._failed_replan(
                old_path,
                inserted,
                affected_start,
                affected_end,
                left_index,
                right_index,
                trigger_sources,
                trigger_ids,
                failure_attributions,
                "no passable anchor remains around the affected path segment",
            )

        local_cells = self._local_window_cells(
            old_path.points[left_index : right_index + 1]
        )
        attempt = new_router.route(
            left_point.cell,
            right_point.cell,
            left_point.time,
            allowed_cells=local_cells,
        )
        if attempt.status != "reachable":
            attribution = diagnose_route_failure(
                self.level,
                new_timeline,
                attempt,
                left_point.cell,
                right_point.cell,
                left_point.time,
            )
            extras = self._trigger_attributions(
                affected_pieces,
                affected_start,
                affected_end,
                new_timeline,
                classification="path_fully_truncated",
            )
            combined = self._merge_attributions(attribution + extras)
            return self._failed_replan(
                old_path,
                inserted,
                affected_start,
                affected_end,
                left_index,
                right_index,
                trigger_sources,
                trigger_ids,
                combined,
                attempt.message or "local window has no route around the new obstacle",
            )

        local_raw = attempt.raw_points
        local_smoothed, _ = smooth_path(self.level, new_timeline, local_raw)
        delta_time = local_smoothed[-1].time - right_point.time

        # The prefix is retained byte-for-byte.  The suffix keeps exactly the
        # same cells and relative timing; only its checkpoint times shift if the
        # local detour takes a different number of ticks.
        prefix_points = old_path.points[:left_index]
        suffix_tail = tuple(
            replace(point, time=point.time + delta_time)
            for point in old_path.points[right_index + 1 :]
        )
        new_points = tuple(prefix_points) + tuple(local_smoothed) + suffix_tail

        if not self._path_is_clear(new_points, new_timeline):
            attribution = diagnose_route_failure(
                self.level,
                new_timeline,
                RouteAttempt(
                    status="unreachable",
                    reason="fine_unreachable",
                    raw_points=old_path.raw_points,
                    region_sequence=old_path.region_sequence,
                    raw_region_sequence=old_path.smoothed_region_sequence,
                    coarse_expansions=attempt.coarse_expansions,
                    fine_expansions=attempt.fine_expansions,
                    fine_segments=attempt.fine_segments,
                    failure_cell=right_point.cell,
                    message="repaired prefix/suffix is no longer time-clear",
                ),
                old_path.start,
                old_path.goal,
                old_path.start_time,
            )
            extras = self._trigger_attributions(
                affected_pieces,
                affected_start,
                affected_end,
                new_timeline,
                classification="path_fully_truncated",
            )
            combined = self._merge_attributions(attribution + extras)
            return self._failed_replan(
                old_path,
                inserted,
                affected_start,
                affected_end,
                left_index,
                right_index,
                trigger_sources,
                trigger_ids,
                combined,
                "suffix timings collide after the local detour shift",
            )

        removed_points = tuple(
            (point.x, point.y, point.time)
            for point in old_path.points[affected_start : affected_end + 1]
        )
        added_points = tuple(
            (point.x, point.y, point.time)
            for point in local_smoothed
        )
        diff = ReplanDiff(
            affected_start=affected_start,
            affected_end=affected_end,
            prefix_unchanged=left_index + 1,
            suffix_unchanged=len(suffix_tail),
            removed_points=removed_points,
            added_points=added_points,
            trigger_source_ids=trigger_sources,
            trigger_obstacle_ids=trigger_ids,
        )

        path_attributions = self._trigger_attributions(
            affected_pieces, affected_start, affected_end, new_timeline
        )
        new_smoothed_regions = observed_region_sequence(self.level, new_points)
        new_region_sequence = new_smoothed_regions or old_path.region_sequence
        new_path = PathResult(
            task_id=old_path.task_id,
            status="reachable",
            classification="local_detour",
            start=old_path.start,
            goal=old_path.goal,
            start_time=old_path.start_time,
            points=new_points,
            raw_points=old_path.raw_points,
            region_sequence=new_region_sequence,
            smoothed_region_sequence=new_smoothed_regions,
            stats=RouteStats(
                coarse_expansions=attempt.coarse_expansions,
                fine_expansions=attempt.fine_expansions,
                coarse_failed=False,
                fine_segments=attempt.fine_segments,
            ),
            attributions=path_attributions,
            message="only the affected window was replanned and re-smoothed",
        )
        return ReplanResult(
            status="repaired",
            classification="local_detour",
            path=new_path,
            diff=diff,
            attributions=path_attributions,
            message=(
                f"replanned old points {affected_start}..{affected_end} "
                f"around {', '.join(trigger_sources)}"
            ),
        )

    def _affected_range(
        self,
        points: Sequence[PathPoint],
        inserted: Sequence[DynamicObstacle],
        timeline: ObstacleTimeline,
    ) -> tuple[int | None, int | None, tuple[DynamicObstacle, ...]]:
        affected_indices: list[int] = []
        affected_pieces: dict[str, DynamicObstacle] = {}

        for index, point in enumerate(points):
            for piece in inserted:
                if point.cell in piece.cells and piece.interval.contains(point.time):
                    affected_indices.append(index)
                    affected_pieces[piece.obstacle_id] = piece

        for index in range(len(points) - 1):
            for collision in segment_collisions(
                self.level, timeline, points[index], points[index + 1]
            ):
                for piece in collision.dynamic_pieces:
                    if not isinstance(piece, DynamicObstacle):
                        continue
                    if piece.obstacle_id not in {item.obstacle_id for item in inserted}:
                        continue
                    affected_indices.extend((index, index + 1))
                    affected_pieces[piece.obstacle_id] = piece

        if not affected_indices:
            return None, None, ()
        return (
            min(affected_indices),
            max(affected_indices),
            tuple(affected_pieces[key] for key in sorted(affected_pieces)),
        )

    def _anchor_is_open(self, point: PathPoint, timeline: ObstacleTimeline) -> bool:
        node = self.level.index.fine_nodes.get(point.cell)
        if node is None or not node.passable:
            return False
        return not timeline.is_blocked(point.cell, point.time)

    def _local_window_cells(
        self, points: Sequence[PathPoint], margin: int = 4
    ) -> frozenset[Cell]:
        xs = [point.x for point in points]
        ys = [point.y for point in points]
        bbox = BBox(
            max(0, min(xs) - margin),
            max(0, min(ys) - margin),
            min(self.level.width - 1, max(xs) + margin),
            min(self.level.height - 1, max(ys) + margin),
        )
        return frozenset(
            cell
            for cell in bbox.cells()
            if cell in self.level.walkable_cells
        )

    def _path_is_clear(
        self, points: Sequence[PathPoint], timeline: ObstacleTimeline
    ) -> bool:
        for start, end in zip(points, points[1:]):
            if segment_collisions(self.level, timeline, start, end):
                return False
        return True

    def _trigger_attributions(
        self,
        pieces: Sequence[DynamicObstacle],
        affected_start: int,
        affected_end: int,
        timeline: ObstacleTimeline,
        *,
        classification: str = "local_detour",
    ) -> tuple[Attribution, ...]:
        result: list[Attribution] = []
        for piece in pieces:
            result.append(
                Attribution(
                    source_id=piece.source_id,
                    obstacle_id=piece.obstacle_id,
                    kind=piece.kind,
                    region_id=piece.region_id,
                    active_start=piece.start,
                    active_end=piece.end,
                    segment_start=affected_start,
                    segment_end=affected_end,
                    classification=classification,
                    message=(
                        f"new source {piece.source_id} in R{piece.region_id} "
                        f"is active [{piece.start}, {piece.end}] and triggered "
                        f"local repair"
                    ),
                    bbox=piece.bbox,
                    triggers_replan=True,
                )
            )
        return tuple(
            sorted(
                result,
                key=lambda item: (
                    item.segment_start,
                    item.source_id,
                    item.region_id,
                    item.active_start,
                    item.obstacle_id,
                ),
            )
        )

    def _merge_attributions(
        self, items: Sequence[Attribution]
    ) -> tuple[Attribution, ...]:
        unique: dict[tuple[str, str], Attribution] = {}
        for item in items:
            unique[(item.obstacle_id, item.classification)] = item
        return tuple(
            sorted(
                unique.values(),
                key=lambda item: (
                    item.segment_start,
                    item.segment_end,
                    item.source_id,
                    item.region_id,
                    item.obstacle_id,
                ),
            )
        )

    def _failed_replan(
        self,
        old_path: PathResult,
        inserted: Sequence[DynamicObstacle],
        affected_start: int,
        affected_end: int,
        left_index: int,
        right_index: int,
        trigger_sources: tuple[str, ...],
        trigger_ids: tuple[str, ...],
        attributions: tuple[Attribution, ...],
        message: str,
    ) -> ReplanResult:
        removed_points = tuple(
            (point.x, point.y, point.time)
            for point in old_path.points[affected_start : affected_end + 1]
        )
        diff = ReplanDiff(
            affected_start=affected_start,
            affected_end=affected_end,
            prefix_unchanged=left_index + 1,
            suffix_unchanged=len(old_path.points) - right_index - 1,
            removed_points=removed_points,
            added_points=(),
            trigger_source_ids=trigger_sources,
            trigger_obstacle_ids=trigger_ids,
        )
        failed_path = PathResult(
            task_id=old_path.task_id,
            status="replan_failed",
            classification="path_fully_truncated",
            start=old_path.start,
            goal=old_path.goal,
            start_time=old_path.start_time,
            points=(),
            raw_points=old_path.raw_points,
            region_sequence=old_path.region_sequence,
            smoothed_region_sequence=old_path.smoothed_region_sequence,
            stats=old_path.stats,
            attributions=attributions,
            message=message,
        )
        return ReplanResult(
            status="failed",
            classification="path_fully_truncated",
            path=failed_path,
            diff=diff,
            attributions=attributions,
            message=message,
        )

