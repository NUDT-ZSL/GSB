"""Dynamic obstacle construction, region splitting and time queries."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Iterator

from .geometry import BBox, Cell, bbox_from_cells
from .model import DynamicObstacle, Interval, Level, StaticObstacle


def _piece_sort_key(piece: DynamicObstacle) -> tuple[object, ...]:
    return (
        piece.start,
        piece.end,
        piece.source_id,
        piece.kind,
        piece.region_id,
        piece.bbox,
        piece.obstacle_id,
    )


@dataclass(frozen=True)
class ObstacleTimeline:
    """Sorted dynamic obstacle pieces with a per-cell time index."""

    pieces: tuple[DynamicObstacle, ...]
    by_cell: dict[Cell, tuple[DynamicObstacle, ...]]

    @classmethod
    def from_level(cls, level: Level) -> "ObstacleTimeline":
        pieces: list[DynamicObstacle] = []
        used_ids: dict[tuple[str, int, int, int], int] = defaultdict(int)

        for source_event in level.source_events:
            cell_groups: dict[int, list[Cell]] = defaultdict(list)
            for cell in source_event.bbox.cells():
                if not level.in_bounds(cell):
                    continue
                region_id = level.region_map.get(cell)
                if region_id is None:
                    continue
                cell_groups[region_id].append(cell)

            for region_id in sorted(cell_groups):
                cells = tuple(sorted(cell_groups[region_id]))
                bbox = bbox_from_cells(cells)
                base = (source_event.source_id, region_id, source_event.interval.start, source_event.interval.end)
                occurrence = used_ids[base]
                used_ids[base] += 1
                suffix = "" if occurrence == 0 else f"#{occurrence + 1}"
                obstacle_id = (
                    f"{source_event.source_id}:{source_event.kind}:"
                    f"R{region_id}:{source_event.interval.start}-{source_event.interval.end}"
                    f"{suffix}"
                )
                pieces.append(
                    DynamicObstacle(
                        obstacle_id=obstacle_id,
                        source_id=source_event.source_id,
                        kind=source_event.kind,
                        state=source_event.state,
                        region_id=region_id,
                        bbox=bbox,
                        cells=frozenset(cells),
                        interval=source_event.interval,
                    )
                )

        pieces.sort(key=_piece_sort_key)
        by_cell_lists: dict[Cell, list[DynamicObstacle]] = defaultdict(list)
        for piece in pieces:
            for cell in piece.cells:
                by_cell_lists[cell].append(piece)
        by_cell = {
            cell: tuple(sorted(cell_pieces, key=_piece_sort_key))
            for cell, cell_pieces in sorted(by_cell_lists.items())
        }
        return cls(pieces=tuple(pieces), by_cell=by_cell)

    @classmethod
    def from_pieces(cls, pieces: Iterable[DynamicObstacle]) -> "ObstacleTimeline":
        unique: dict[str, DynamicObstacle] = {}
        for piece in pieces:
            unique.setdefault(piece.obstacle_id, piece)
        ordered = tuple(sorted(unique.values(), key=_piece_sort_key))
        by_cell_lists: dict[Cell, list[DynamicObstacle]] = defaultdict(list)
        for piece in ordered:
            for cell in piece.cells:
                by_cell_lists[cell].append(piece)
        by_cell = {
            cell: tuple(sorted(cell_pieces, key=_piece_sort_key))
            for cell, cell_pieces in sorted(by_cell_lists.items())
        }
        return cls(pieces=ordered, by_cell=by_cell)

    def active_pieces(self, time: int) -> tuple[DynamicObstacle, ...]:
        return tuple(piece for piece in self.pieces if piece.interval.contains(time))

    def blocking_pieces(self, cell: Cell, time: int) -> tuple[DynamicObstacle, ...]:
        return tuple(
            piece for piece in self.by_cell.get(cell, ()) if piece.interval.contains(time)
        )

    def is_blocked(self, cell: Cell, time: int) -> bool:
        for piece in self.by_cell.get(cell, ()):
            if piece.interval.contains(time):
                return True
        return False

    def pieces_for_sources(self, source_ids: Iterable[str]) -> tuple[DynamicObstacle, ...]:
        wanted = frozenset(source_ids)
        return tuple(piece for piece in self.pieces if piece.source_id in wanted)

    def without_sources(self, source_ids: Iterable[str]) -> "ObstacleTimeline":
        wanted = frozenset(source_ids)
        return ObstacleTimeline.from_pieces(
            piece for piece in self.pieces if piece.source_id not in wanted
        )

    def with_pieces(self, extra_pieces: Iterable[DynamicObstacle]) -> "ObstacleTimeline":
        return ObstacleTimeline.from_pieces((*self.pieces, *tuple(extra_pieces)))

    def pieces_for_cell(self, cell: Cell) -> tuple[DynamicObstacle, ...]:
        return self.by_cell.get(cell, ())

    def overlaps_interval(self, start: int, end: int) -> tuple[DynamicObstacle, ...]:
        return tuple(piece for piece in self.pieces if piece.interval.overlap(start, end))

    def event_boundaries(self) -> tuple[int, ...]:
        values = {0}
        for piece in self.pieces:
            values.add(piece.start)
            values.add(piece.end + 1)
        return tuple(sorted(values))

    def next_boundary(self, time: int) -> int | None:
        candidates = [
            boundary
            for boundary in self.event_boundaries()
            if boundary > time
        ]
        return candidates[0] if candidates else None

    def pieces_covering_cells(self, cells: Iterable[Cell], interval: Interval | None = None) -> tuple[DynamicObstacle, ...]:
        cell_set = frozenset(cells)
        result: list[DynamicObstacle] = []
        for piece in self.pieces:
            if interval is not None and not piece.interval.overlap(interval.start, interval.end):
                continue
            if piece.cells.intersection(cell_set):
                result.append(piece)
        return tuple(result)

    def source_summary(self) -> tuple[dict[str, object], ...]:
        grouped: dict[str, list[DynamicObstacle]] = defaultdict(list)
        for piece in self.pieces:
            grouped[piece.source_id].append(piece)
        output: list[dict[str, object]] = []
        for source_id in sorted(grouped):
            pieces = grouped[source_id]
            output.append(
                {
                    "source_id": source_id,
                    "kind": pieces[0].kind,
                    "regions": sorted({piece.region_id for piece in pieces}),
                    "intervals": sorted({(piece.start, piece.end) for piece in pieces}),
                    "pieces": len(pieces),
                }
            )
        return tuple(output)


def static_obstacle_at(
    level: Level, cell: Cell
) -> tuple[StaticObstacle, ...]:
    return tuple(
        obstacle
        for obstacle in level.static_obstacles
        if cell in obstacle.cells
    )


def dynamic_pieces_in_bbox(
    timeline: ObstacleTimeline, bbox: BBox
) -> tuple[DynamicObstacle, ...]:
    return tuple(
        piece
        for piece in timeline.pieces
        if piece.bbox.intersects(bbox)
    )

