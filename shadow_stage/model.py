"""Immutable value objects shared by parsing, routing and diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from .geometry import BBox, Cell


@dataclass(frozen=True)
class FineNode:
    """A cell in the detailed graph.

    ``passable`` describes static traversability only.  Dynamic blockage is
    evaluated against the shared :class:`ObstacleTimeline` at a logical time.
    """

    cell: Cell
    passable: bool
    region_id: int
    neighbors: tuple[Cell, ...]


@dataclass(frozen=True)
class RegionNode:
    """An aggregated region node in the coarse graph."""

    region_id: int
    passable: bool
    neighbors: tuple[int, ...]


@dataclass(frozen=True)
class StageIndex:
    """The single index shared by both path layers and attribution."""

    width: int
    height: int
    fine_nodes: dict[Cell, FineNode]
    region_nodes: dict[int, RegionNode]
    region_cells: dict[int, tuple[Cell, ...]]

    def fine_node(self, cell: Cell) -> FineNode | None:
        return self.fine_nodes.get(cell)

    def region_of(self, cell: Cell) -> int | None:
        node = self.fine_nodes.get(cell)
        return node.region_id if node is not None else None

    def statically_passable(self, cell: Cell) -> bool:
        node = self.fine_nodes.get(cell)
        return bool(node and node.passable)


@dataclass(frozen=True)
class StaticObstacle:
    source_id: str
    bbox: BBox
    cells: frozenset[Cell]
    region_ids: tuple[int, ...]
    kind: str = "static_wall"


@dataclass(frozen=True)
class Interval:
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise ValueError(f"invalid interval [{self.start}, {self.end}]")

    def contains(self, time: int) -> bool:
        return self.start <= time <= self.end

    def overlap(self, start: int, end: int) -> bool:
        return self.start <= end and start <= self.end

    def as_list(self) -> list[int]:
        return [self.start, self.end]


@dataclass(frozen=True)
class DynamicSourceEvent:
    """A parsed mechanism/actor event before per-region splitting."""

    source_id: str
    kind: str
    bbox: BBox
    interval: Interval
    state: str


@dataclass(frozen=True)
class DynamicObstacle:
    """One region-clipped piece of a dynamic source event."""

    obstacle_id: str
    source_id: str
    kind: str
    state: str
    region_id: int
    bbox: BBox
    cells: frozenset[Cell]
    interval: Interval

    @property
    def start(self) -> int:
        return self.interval.start

    @property
    def end(self) -> int:
        return self.interval.end


@dataclass(frozen=True)
class Mission:
    task_id: str
    start: Cell
    goal: Cell
    start_time: int = 0
    withhold_sources: tuple[str, ...] = ()

    def key(self) -> str:
        return f"{self.task_id}@{self.start_time}"


@dataclass(frozen=True)
class PathPoint:
    x: int
    y: int
    time: int
    region_id: int

    @property
    def cell(self) -> Cell:
        return (self.x, self.y)

    def as_dict(self) -> dict[str, int]:
        return {
            "x": self.x,
            "y": self.y,
            "time": self.time,
            "region_id": self.region_id,
        }


DiagnosisKind = Literal[
    "target_unwalkable",
    "path_fully_truncated",
    "local_detour",
    "clear",
    "start_unwalkable",
]


@dataclass(frozen=True)
class Attribution:
    source_id: str
    obstacle_id: str
    kind: str
    region_id: int
    active_start: int
    active_end: int
    segment_start: int
    segment_end: int
    classification: str
    message: str
    bbox: BBox
    triggers_replan: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "obstacle_id": self.obstacle_id,
            "kind": self.kind,
            "region_id": self.region_id,
            "active_interval": [self.active_start, self.active_end],
            "segment": [self.segment_start, self.segment_end],
            "classification": self.classification,
            "message": self.message,
            "bbox": self.bbox.as_list(),
            "triggers_replan": self.triggers_replan,
        }


@dataclass
class RouteStats:
    coarse_expansions: int = 0
    fine_expansions: int = 0
    coarse_failed: bool = False
    fine_segments: int = 0


@dataclass
class PathResult:
    task_id: str
    status: str
    classification: str
    start: Cell
    goal: Cell
    start_time: int
    points: tuple[PathPoint, ...]
    raw_points: tuple[PathPoint, ...]
    region_sequence: tuple[int, ...]
    smoothed_region_sequence: tuple[int, ...]
    stats: RouteStats
    attributions: tuple[Attribution, ...] = ()
    message: str = ""

    @property
    def reachable(self) -> bool:
        return self.status == "reachable"

    @property
    def goal_time(self) -> int | None:
        return self.points[-1].time if self.points else None

    def as_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "task_id": self.task_id,
            "status": self.status,
            "classification": self.classification,
            "start": list(self.start),
            "goal": list(self.goal),
            "start_time": self.start_time,
            "goal_time": self.goal_time,
            "region_sequence": list(self.region_sequence),
            "smoothed_region_sequence": list(self.smoothed_region_sequence),
            "path": [point.as_dict() for point in self.points],
            "point_count": len(self.points),
            "stats": {
                "coarse_expansions": self.stats.coarse_expansions,
                "fine_expansions": self.stats.fine_expansions,
                "coarse_failed": self.stats.coarse_failed,
                "fine_segments": self.stats.fine_segments,
            },
            "attributions": [item.as_dict() for item in self.attributions],
            "message": self.message,
        }
        if include_raw:
            result["raw_path"] = [point.as_dict() for point in self.raw_points]
        return result


@dataclass(frozen=True)
class ReplanDiff:
    affected_start: int
    affected_end: int
    prefix_unchanged: int
    suffix_unchanged: int
    removed_points: tuple[tuple[int, int, int], ...]
    added_points: tuple[tuple[int, int, int], ...]
    trigger_source_ids: tuple[str, ...]
    trigger_obstacle_ids: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "affected_start_index": self.affected_start,
            "affected_end_index": self.affected_end,
            "unchanged_prefix_points": self.prefix_unchanged,
            "unchanged_suffix_points": self.suffix_unchanged,
            "removed_points": [list(point) for point in self.removed_points],
            "added_points": [list(point) for point in self.added_points],
            "trigger_source_ids": list(self.trigger_source_ids),
            "trigger_obstacle_ids": list(self.trigger_obstacle_ids),
        }


@dataclass
class ReplanResult:
    status: str
    classification: str
    path: PathResult
    diff: ReplanDiff
    attributions: tuple[Attribution, ...] = ()
    message: str = ""

    def as_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        return {
            "status": self.status,
            "classification": self.classification,
            "diff": self.diff.as_dict(),
            "path": self.path.as_dict(include_raw=include_raw),
            "attributions": [item.as_dict() for item in self.attributions],
            "message": self.message,
        }


@dataclass(frozen=True)
class Level:
    name: str
    seed: int
    width: int
    height: int
    walkable_cells: frozenset[Cell]
    region_map: dict[Cell, int]
    static_obstacles: tuple[StaticObstacle, ...]
    source_events: tuple[DynamicSourceEvent, ...]
    missions: tuple[Mission, ...]
    timeline_end: int
    index: StageIndex

    def statically_passable(self, cell: Cell) -> bool:
        return cell in self.walkable_cells

    def region_of(self, cell: Cell) -> int | None:
        return self.region_map.get(cell)

    def in_bounds(self, cell: Cell) -> bool:
        x, y = cell
        return 0 <= x < self.width and 0 <= y < self.height

