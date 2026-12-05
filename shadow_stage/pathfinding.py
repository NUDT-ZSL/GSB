"""Coarse region routing and detailed time-aware A* routing."""

from __future__ import annotations

import heapq
from collections import deque
from dataclasses import dataclass
from typing import Iterable, Literal

from .geometry import Cell
from .model import Level, PathPoint
from .obstacles import ObstacleTimeline


FailureReason = Literal[
    "target_unwalkable",
    "start_unwalkable",
    "start_blocked",
    "coarse_unreachable",
    "fine_unreachable",
]


@dataclass(frozen=True)
class CoarseRoute:
    regions: tuple[int, ...]
    expansions: int


@dataclass
class FineSearchResult:
    cells: tuple[Cell, ...]
    times: tuple[int, ...]
    expansions: int


@dataclass
class RouteAttempt:
    status: str
    reason: FailureReason | None
    raw_points: tuple[PathPoint, ...]
    region_sequence: tuple[int, ...]
    raw_region_sequence: tuple[int, ...]
    coarse_expansions: int
    fine_expansions: int
    fine_segments: int
    failure_cell: Cell | None = None
    message: str = ""


class CoarseRouter:
    def __init__(self, level: Level) -> None:
        self.level = level
        self.index = level.index
        self.last_expansions = 0

    def find_region_path(
        self,
        start_region: int,
        goal_region: int,
        allowed_regions: frozenset[int] | None = None,
    ) -> CoarseRoute | None:
        self.last_expansions = 0
        if start_region == goal_region:
            self.last_expansions = 1
            return CoarseRoute((start_region,), 1)
        start_node = self.index.region_nodes.get(start_region)
        goal_node = self.index.region_nodes.get(goal_region)
        if start_node is None or goal_node is None:
            return None
        if not start_node.passable or not goal_node.passable:
            return None

        frontier: list[tuple[int, int, int]] = [(0, 0, start_region)]
        best: dict[int, int] = {start_region: 0}
        parent: dict[int, int] = {}
        expansions = 0

        while frontier:
            _, cost, region_id = heapq.heappop(frontier)
            if cost != best.get(region_id):
                continue
            expansions += 1
            if region_id == goal_region:
                path: list[int] = [region_id]
                cursor = region_id
                while cursor in parent:
                    cursor = parent[cursor]
                    path.append(cursor)
                path.reverse()
                self.last_expansions = expansions
                return CoarseRoute(tuple(path), expansions)

            node = self.index.region_nodes[region_id]
            for neighbor in node.neighbors:
                neighbor_node = self.index.region_nodes.get(neighbor)
                if neighbor_node is None or not neighbor_node.passable:
                    continue
                if allowed_regions is not None and neighbor not in allowed_regions:
                    continue
                next_cost = cost + 1
                if next_cost <= best.get(neighbor, 1 << 60):
                    # Lexicographic tie-breaking on lower region id gives
                    # byte-for-byte stable records across runs.
                    if next_cost == best.get(neighbor) and neighbor > region_id:
                        continue
                    best[neighbor] = next_cost
                    parent[neighbor] = region_id
                    heapq.heappush(frontier, (next_cost, next_cost, neighbor))
        self.last_expansions = expansions
        return None

    def iter_region_paths(
        self,
        start_region: int,
        goal_region: int,
        allowed_regions: frozenset[int] | None = None,
        *,
        limit: int = 32,
    ) -> tuple[CoarseRoute, ...]:
        """Enumerate deterministic simple region paths, shortest first."""

        start_node = self.index.region_nodes.get(start_region)
        goal_node = self.index.region_nodes.get(goal_region)
        if (
            start_node is None
            or goal_node is None
            or not start_node.passable
            or not goal_node.passable
        ):
            return ()
        if start_region == goal_region:
            return (CoarseRoute((start_region,), 1),)

        frontier: list[tuple[int, tuple[int, ...]]] = [(0, (start_region,))]
        produced: list[CoarseRoute] = []
        expansions = 0
        while frontier and len(produced) < limit and expansions < max(512, limit * 64):
            cost, path = heapq.heappop(frontier)
            expansions += 1
            region_id = path[-1]
            if region_id == goal_region:
                produced.append(CoarseRoute(path, expansions))
                continue
            node = self.index.region_nodes[region_id]
            for neighbor in node.neighbors:
                if neighbor in path:
                    continue
                neighbor_node = self.index.region_nodes.get(neighbor)
                if neighbor_node is None or not neighbor_node.passable:
                    continue
                if allowed_regions is not None and neighbor not in allowed_regions:
                    continue
                heapq.heappush(frontier, (cost + 1, path + (neighbor,)))
        return tuple(produced)


class FineRouter:
    def __init__(self, level: Level, timeline: ObstacleTimeline) -> None:
        self.level = level
        self.index = level.index
        self.timeline = timeline

    def _static_distance_map(
        self,
        targets: Iterable[Cell],
        allowed_region: int,
        allowed_cells: frozenset[Cell] | None = None,
    ) -> dict[Cell, int]:
        queue: deque[Cell] = deque()
        distance: dict[Cell, int] = {}
        for target in sorted(set(targets)):
            node = self.index.fine_nodes.get(target)
            if node is None or not node.passable or node.region_id != allowed_region:
                continue
            if allowed_cells is not None and target not in allowed_cells:
                continue
            distance[target] = 0
            queue.append(target)
        while queue:
            cell = queue.popleft()
            base = distance[cell]
            for neighbor in self.index.fine_nodes[cell].neighbors:
                if neighbor in distance:
                    continue
                node = self.index.fine_nodes[neighbor]
                if not node.passable or node.region_id != allowed_region:
                    continue
                if allowed_cells is not None and neighbor not in allowed_cells:
                    continue
                distance[neighbor] = base + 1
                queue.append(neighbor)
        return distance

    def search(
        self,
        start: Cell,
        targets: frozenset[Cell],
        start_time: int,
        allowed_region: int,
        deadline: int,
        *,
        transition_region: int | None = None,
        allowed_cells: frozenset[Cell] | None = None,
    ) -> FineSearchResult | None:
        """Time-aware A* restricted to one coarse region.

        State is ``(cell, logical_time)``.  Arrival time matters because a gate
        can be open at one time and closed a few ticks later.
        """

        if start not in targets:
            node = self.index.fine_nodes.get(start)
            if node is None or not node.passable or node.region_id != allowed_region:
                return None
            if allowed_cells is not None and start not in allowed_cells:
                return None
        if self.timeline.is_blocked(start, start_time):
            return None

        distance = self._static_distance_map(targets, allowed_region, allowed_cells)
        if not distance:
            return None

        def target_ready(cell: Cell, time: int) -> bool:
            if cell not in targets:
                return False
            if transition_region is None:
                return True
            for neighbor in self.index.fine_nodes[cell].neighbors:
                neighbor_node = self.index.fine_nodes[neighbor]
                if not neighbor_node.passable or neighbor_node.region_id != transition_region:
                    continue
                if allowed_cells is not None and neighbor not in allowed_cells:
                    continue
                if not self.timeline.is_blocked(neighbor, time + 1):
                    return True
            return False

        heuristic = distance
        start_state = (start, start_time)
        frontier = [(heuristic.get(start, 1 << 30), 0, start[1], start[0], start_time)]
        best_cost = {start_state: 0}
        parent = {}
        expansions = 0
        max_expansions = max(50000, self.level.width * self.level.height * 12)

        while frontier:
            estimated, cost, y, x, time = heapq.heappop(frontier)
            cell = (x, y)
            state = (cell, time)
            if cost != best_cost.get(state):
                continue
            expansions += 1
            if target_ready(cell, time):
                cells = [cell]
                times = [time]
                cursor = state
                while cursor in parent:
                    cursor = parent[cursor]
                    cells.append(cursor[0])
                    times.append(cursor[1])
                cells.reverse()
                times.reverse()
                return FineSearchResult(tuple(cells), tuple(times), expansions)

            if expansions > max_expansions:
                return None

            for neighbor in self.index.fine_nodes[cell].neighbors:
                node = self.index.fine_nodes[neighbor]
                if not node.passable or node.region_id != allowed_region:
                    continue
                if allowed_cells is not None and neighbor not in allowed_cells:
                    continue
                # Reject loops.  A loop is only useful to "wait" in place,
                # which would let a path hide until an event closes and then
                # produce a schedule that contradicts the current time slice.
                ancestor: tuple[Cell, int] | None = state
                repeats = False
                while ancestor is not None:
                    if ancestor[0] == neighbor:
                        repeats = True
                        break
                    ancestor = parent.get(ancestor)
                if repeats:
                    continue
                next_time = time + 1
                if next_time > deadline:
                    continue
                if self.timeline.is_blocked(neighbor, next_time):
                    continue
                next_state = (neighbor, next_time)
                next_cost = cost + 1
                previous = best_cost.get(next_state)
                if previous is not None and next_cost >= previous:
                    continue
                best_cost[next_state] = next_cost
                parent[next_state] = state
                h_value = heuristic.get(neighbor, 1 << 30)
                heapq.heappush(
                    frontier,
                    (
                        next_cost + h_value,
                        next_cost,
                        neighbor[1],
                        neighbor[0],
                        next_time,
                    ),
                )
        return None


class HierarchicalRouter:
    def __init__(self, level: Level, timeline: ObstacleTimeline) -> None:
        self.level = level
        self.timeline = timeline
        self.coarse = CoarseRouter(level)
        self.fine = FineRouter(level, timeline)

    def _point(self, cell: Cell, time: int) -> PathPoint:
        node = self.level.index.fine_nodes[cell]
        return PathPoint(cell[0], cell[1], time, node.region_id)

    @staticmethod
    def _compress_regions(points: Iterable[PathPoint]) -> tuple[int, ...]:
        sequence: list[int] = []
        for point in points:
            if not sequence or point.region_id != sequence[-1]:
                sequence.append(point.region_id)
        return tuple(sequence)

    def _static_shortest_distance(
        self,
        start: Cell,
        goal: Cell,
        allowed_cells: frozenset[Cell] | None,
    ) -> int | None:
        queue: deque[Cell] = deque([start])
        distance: dict[Cell, int] = {start: 0}
        while queue:
            cell = queue.popleft()
            if cell == goal:
                return distance[cell]
            for neighbor in self.level.index.fine_nodes[cell].neighbors:
                if neighbor in distance:
                    continue
                if not self.level.index.fine_nodes[neighbor].passable:
                    continue
                if allowed_cells is not None and neighbor not in allowed_cells:
                    continue
                distance[neighbor] = distance[cell] + 1
                queue.append(neighbor)
        return None

    def route(
        self,
        start: Cell,
        goal: Cell,
        start_time: int,
        *,
        allowed_cells: frozenset[Cell] | None = None,
    ) -> RouteAttempt:
        start_node = self.level.index.fine_nodes.get(start)
        goal_node = self.level.index.fine_nodes.get(goal)

        if goal_node is None or not goal_node.passable:
            return RouteAttempt(
                status="unreachable",
                reason="target_unwalkable",
                raw_points=(),
                region_sequence=(),
                raw_region_sequence=(),
                coarse_expansions=0,
                fine_expansions=0,
                fine_segments=0,
                failure_cell=goal,
                message=f"goal {goal} is outside the stage or statically blocked",
            )
        if start_node is None or not start_node.passable:
            return RouteAttempt(
                status="unreachable",
                reason="start_unwalkable",
                raw_points=(),
                region_sequence=(),
                raw_region_sequence=(),
                coarse_expansions=0,
                fine_expansions=0,
                fine_segments=0,
                failure_cell=start,
                message=f"start {start} is outside the stage or statically blocked",
            )
        if self.timeline.is_blocked(start, start_time):
            return RouteAttempt(
                status="unreachable",
                reason="start_blocked",
                raw_points=(),
                region_sequence=(),
                raw_region_sequence=(),
                coarse_expansions=0,
                fine_expansions=0,
                fine_segments=0,
                failure_cell=start,
                message=f"start {start} is dynamically blocked at time {start_time}",
            )

        if allowed_cells is not None and (
            start not in allowed_cells or goal not in allowed_cells
        ):
            return RouteAttempt(
                status="unreachable",
                reason="fine_unreachable",
                raw_points=(),
                region_sequence=(),
                raw_region_sequence=(),
                coarse_expansions=0,
                fine_expansions=0,
                fine_segments=0,
                failure_cell=start,
                message="start or goal lies outside the local replan window",
            )

        allowed_regions: frozenset[int] | None = None
        if allowed_cells is not None:
            allowed_regions = frozenset(
                self.level.region_map[cell] for cell in allowed_cells
            )
        coarse_route = self.coarse.find_region_path(
            start_node.region_id, goal_node.region_id, allowed_regions
        )
        if coarse_route is None:
            return RouteAttempt(
                status="unreachable",
                reason="coarse_unreachable",
                raw_points=(),
                region_sequence=(),
                raw_region_sequence=(),
                coarse_expansions=self.coarse.last_expansions,
                fine_expansions=0,
                fine_segments=0,
                failure_cell=goal,
                message=(
                    f"region graph has no route from R{start_node.region_id} "
                    f"to R{goal_node.region_id}; fine search skipped"
                ),
            )

        static_distance = self._static_shortest_distance(
            start, goal, allowed_cells
        )
        if static_distance is None:
            static_distance = self.level.width * self.level.height
        # Paths may detour around an obstruction, but they may not spend a
        # stage-sized amount of extra time wandering until an event closes.
        deadline = start_time + static_distance + max(
            self.level.width, self.level.height
        ) + 8
        candidates = [coarse_route]
        for alternate in self.coarse.iter_region_paths(
            start_node.region_id,
            goal_node.region_id,
            allowed_regions,
            limit=12,
        ):
            if alternate.regions != coarse_route.regions:
                candidates.append(alternate)
            if len(candidates) >= 12:
                break

        total_fine_expansions = 0
        total_fine_segments = 0
        last_failure: RouteAttempt | None = None
        for candidate in candidates:
            attempt = self._route_region_sequence(
                candidate,
                start,
                goal,
                start_time,
                deadline,
                allowed_cells=allowed_cells,
            )
            total_fine_expansions += attempt.fine_expansions
            total_fine_segments += attempt.fine_segments
            if attempt.status == "reachable":
                attempt.fine_expansions = total_fine_expansions
                attempt.fine_segments = total_fine_segments
                return attempt
            last_failure = attempt

        if last_failure is None:
            last_failure = RouteAttempt(
                status="unreachable",
                reason="fine_unreachable",
                raw_points=(),
                region_sequence=coarse_route.regions,
                raw_region_sequence=(),
                coarse_expansions=coarse_route.expansions,
                fine_expansions=total_fine_expansions,
                fine_segments=total_fine_segments,
                failure_cell=start,
                message="no region sequence produced a detailed route",
            )
        last_failure.coarse_expansions = coarse_route.expansions
        last_failure.fine_expansions = total_fine_expansions
        last_failure.fine_segments = total_fine_segments
        last_failure.message = (
            (last_failure.message + "; ") if last_failure.message else ""
        ) + "all deterministic coarse-region alternatives failed in the detailed layer"
        return last_failure

    def _route_region_sequence(
        self,
        coarse_route: CoarseRoute,
        start: Cell,
        goal: Cell,
        start_time: int,
        deadline: int,
        *,
        allowed_cells: frozenset[Cell] | None = None,
    ) -> RouteAttempt:
        region_sequence = coarse_route.regions
        current_cell = start
        current_time = start_time
        raw_points: list[PathPoint] = [self._point(current_cell, current_time)]
        fine_expansions = 0
        fine_segments = 0

        for index, region_id in enumerate(region_sequence):
            is_last = index == len(region_sequence) - 1
            if is_last:
                targets = frozenset({goal})
                transition_region = None
            else:
                next_region = region_sequence[index + 1]
                targets = frozenset(
                    cell
                    for cell in self.level.index.region_cells.get(region_id, ())
                    if cell in self.level.walkable_cells
                    and (allowed_cells is None or cell in allowed_cells)
                    and any(
                        neighbor in self.level.walkable_cells
                        and self.level.region_map[neighbor] == next_region
                        and (allowed_cells is None or neighbor in allowed_cells)
                        for neighbor in self.level.index.fine_nodes[cell].neighbors
                    )
                )
                transition_region = next_region

            search = self.fine.search(
                current_cell,
                targets,
                current_time,
                region_id,
                deadline,
                transition_region=transition_region,
                allowed_cells=allowed_cells,
            )
            if search is None:
                return RouteAttempt(
                    status="unreachable",
                    reason="fine_unreachable",
                    raw_points=tuple(raw_points),
                    region_sequence=region_sequence,
                    raw_region_sequence=self._compress_regions(raw_points),
                    coarse_expansions=coarse_route.expansions,
                    fine_expansions=fine_expansions,
                    fine_segments=fine_segments,
                    failure_cell=current_cell,
                    message=(
                        f"no time-aware cell route from {current_cell} "
                        f"inside R{region_id}"
                    ),
                )

            fine_segments += 1
            fine_expansions += search.expansions
            for cell, time in zip(search.cells[1:], search.times[1:]):
                raw_points.append(self._point(cell, time))
            current_cell = search.cells[-1]
            current_time = search.times[-1]

            if not is_last:
                next_region = region_sequence[index + 1]
                candidates = [
                    neighbor
                    for neighbor in self.level.index.fine_nodes[current_cell].neighbors
                    if neighbor in self.level.walkable_cells
                    and self.level.region_map[neighbor] == next_region
                    and (allowed_cells is None or neighbor in allowed_cells)
                    and not self.timeline.is_blocked(neighbor, current_time + 1)
                ]
                if not candidates:
                    return RouteAttempt(
                        status="unreachable",
                        reason="fine_unreachable",
                        raw_points=tuple(raw_points),
                        region_sequence=region_sequence,
                        raw_region_sequence=self._compress_regions(raw_points),
                        coarse_expansions=coarse_route.expansions,
                        fine_expansions=fine_expansions,
                        fine_segments=fine_segments,
                        failure_cell=current_cell,
                        message=f"no open transition from R{region_id} to R{next_region}",
                    )
                current_cell = sorted(candidates)[0]
                current_time += 1
                raw_points.append(self._point(current_cell, current_time))

        return RouteAttempt(
            status="reachable",
            reason=None,
            raw_points=tuple(raw_points),
            region_sequence=region_sequence,
            raw_region_sequence=self._compress_regions(raw_points),
            coarse_expansions=coarse_route.expansions,
            fine_expansions=fine_expansions,
            fine_segments=fine_segments,
            message="",
        )

