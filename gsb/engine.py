from __future__ import annotations

import hashlib
import heapq
from dataclasses import dataclass, field
from typing import Any, Iterable

from .errors import BusinessError, make_error
from .loader import (
    EventSpec,
    GroupSpec,
    LinkSpec,
    ProjectSpec,
    StationSpec,
    canonical_json,
)

EPSILON = 1e-9


def _clean_number(value: int | float) -> int | float:
    numeric = float(value)
    if numeric.is_integer():
        return int(numeric)
    return numeric


@dataclass
class LinkState:
    spec: LinkSpec
    health: int | float = 1
    healthy: bool = True

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def capacity(self) -> int | float:
        return self.spec.capacity


@dataclass
class HopState:
    link_id: str
    from_station: str
    to_station: str
    allocation: int | float

    def to_dict(self) -> dict[str, Any]:
        return {
            "link_id": self.link_id,
            "from_station": self.from_station,
            "to_station": self.to_station,
            "allocation": self.allocation,
        }


@dataclass
class SegmentState:
    index: int
    required_from: str
    required_to: str
    hops: list[HopState] = field(default_factory=list)

    @property
    def path_stations(self) -> list[str]:
        if not self.hops:
            return []
        result = [self.hops[0].from_station]
        result.extend(hop.to_station for hop in self.hops)
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_index": self.index,
            "from_station": self.required_from,
            "to_station": self.required_to,
            "path_stations": self.path_stations,
            "hops": [hop.to_dict() for hop in self.hops],
            "allocated": (
                self.hops[0].allocation
                if self.hops and all(hop.allocation == self.hops[0].allocation for hop in self.hops)
                else 0
            ),
        }


@dataclass
class GroupState:
    spec: GroupSpec
    status: str = "pending"
    segments: list[SegmentState] = field(default_factory=list)
    cause: dict[str, Any] | None = None
    admitted: bool = False
    attempts: int = 0
    deferred_at: int | float | None = None
    touched_links: set[str] = field(default_factory=set)

    @property
    def id(self) -> str:
        return self.spec.id

    def path_stations(self) -> list[str]:
        if self.status != "allocated":
            return []
        result: list[str] = []
        for segment in sorted(self.segments, key=lambda item: item.index):
            nodes = segment.path_stations
            if not nodes:
                return []
            if result:
                if result[-1] != nodes[0]:
                    return []
                result.extend(nodes[1:])
            else:
                result.extend(nodes)
        return result


def _event_spec(value: EventSpec | dict[str, Any]) -> EventSpec:
    if isinstance(value, EventSpec):
        return value
    return EventSpec(
        id=str(value.get("id") or value.get("event_id") or ""),
        time=value.get("time", value.get("logical_time", 0)),
        kind=str(value.get("type") or value.get("kind") or "interrupt"),
        link_id=str(value.get("link_id") or value.get("link") or ""),
        health=value.get("health", 0 if value.get("type") == "interrupt" else 1),
        index=int(value.get("index", 0)),
    )


class Simulation:
    """Deterministic in-memory simulation.

    The class intentionally has no wall-clock or random dependency.  Replaying the
    same project and event sequence from a fresh instance yields identical ledgers.
    """

    def __init__(self, project: ProjectSpec) -> None:
        self.project = project
        self.stations: dict[str, StationSpec] = project.stations_by_id
        self.links: dict[str, LinkState] = {
            spec.id: LinkState(spec=spec) for spec in project.links
        }
        self.groups: dict[str, GroupState] = {
            spec.id: GroupState(spec=spec) for spec in project.groups
        }
        self.adjacency: dict[str, list[tuple[str, str]]] = {
            station_id: [] for station_id in self.stations
        }
        for link in project.links:
            self.adjacency.setdefault(link.source, []).append((link.id, link.target))
            if (not project.directed) or link.bidirectional:
                self.adjacency.setdefault(link.target, []).append((link.id, link.source))
        for values in self.adjacency.values():
            values.sort(key=lambda item: (item[0], item[1]))

        self.current_time: int | float = 0
        self.applied_events: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.finalized = False
        self.initialize()

    # ------------------------------------------------------------------
    # Initialisation and admission
    # ------------------------------------------------------------------
    def initialize(self) -> dict[str, Any]:
        """Allocate groups that are already available at logical time zero."""
        return self._admit_until(0)

    def _admit_until(self, logical_time: int | float) -> dict[str, Any]:
        candidates = [
            group
            for group in self.groups.values()
            if not group.admitted and group.spec.arrival_time <= logical_time
        ]
        candidates.sort(
            key=lambda group: (
                group.spec.arrival_time,
                -group.spec.priority,
                group.id,
            )
        )
        admitted_entries: list[dict[str, Any]] = []
        deferred_entries: list[dict[str, Any]] = []
        for group in candidates:
            group.admitted = True
            result = self._attempt_group(group)
            admitted_entries.append(result)
            if result["status"] != "allocated":
                deferred_entries.append(result)
        if candidates:
            self.current_time = max(self.current_time, float(logical_time))
        return {
            "logical_time": logical_time,
            "admitted": admitted_entries,
            "deferred": deferred_entries,
        }

    def _segment_plan(self, group: GroupSpec) -> list[tuple[str, str]]:
        sequence = group.station_sequence
        if not sequence:
            sequence = [group.source, group.destination]
        return [
            (sequence[index], sequence[index + 1])
            for index in range(len(sequence) - 1)
        ]

    def _attempt_group(self, group: GroupState) -> dict[str, Any]:
        group.attempts += 1
        plan = self._segment_plan(group.spec)
        if not plan:
            cause = self._cause(
                "PATH_UNREACHABLE",
                "station",
                group.spec.source,
                "observation group has no inter-station segment",
                segment_index=0,
                from_station=group.spec.source,
                to_station=group.spec.destination,
            )
            return self._defer_group(group, cause)

        link_avail, station_avail = self._available_maps(exclude_group=group.id)
        used_vertices: set[str] = set()
        used_links: set[str] = set()
        new_segments: list[SegmentState] = []
        mandatory = group.spec.station_sequence or [
            group.spec.source,
            group.spec.destination,
        ]

        for index, (required_from, required_to) in enumerate(plan):
            forbidden = set(mandatory) - {required_from, required_to}
            forbidden.update(used_vertices - {required_from})
            route, cause = self._choose_segment_route(
                required_from,
                required_to,
                group.spec.length,
                index,
                forbidden,
                used_links,
                link_avail,
                station_avail,
            )
            if route is None:
                return self._defer_group(group, cause)
            nodes, link_ids = route
            hops = [
                HopState(
                    link_id=link_id,
                    from_station=nodes[hop_index],
                    to_station=nodes[hop_index + 1],
                    allocation=group.spec.length,
                )
                for hop_index, link_id in enumerate(link_ids)
            ]
            new_segments.append(
                SegmentState(
                    index=index,
                    required_from=required_from,
                    required_to=required_to,
                    hops=hops,
                )
            )
            used_vertices.update(nodes)
            used_links.update(link_ids)

        if not self._segments_form_valid_path(new_segments, group.spec):
            cause = self._cause(
                "PATH_UNREACHABLE",
                "station",
                group.spec.source,
                "no acyclic route can connect the required group endpoints",
                segment_index=0,
                from_station=group.spec.source,
                to_station=group.spec.destination,
            )
            return self._defer_group(group, cause)

        group.status = "allocated"
        group.segments = new_segments
        group.cause = None
        group.deferred_at = None
        return self._result_for_group(group)

    def _defer_group(
        self, group: GroupState, cause: dict[str, Any]
    ) -> dict[str, Any]:
        group.status = "deferred"
        group.segments = []
        group.cause = cause
        group.deferred_at = self.current_time
        return self._result_for_group(group)

    def _result_for_group(self, group: GroupState) -> dict[str, Any]:
        return {
            "group_id": group.id,
            "priority": group.spec.priority,
            "length": group.spec.length,
            "status": group.status,
            "segments": [
                {
                    "segment_index": segment.index,
                    "from_station": segment.required_from,
                    "to_station": segment.required_to,
                    "path_stations": segment.path_stations,
                    "hops": [hop.to_dict() for hop in segment.hops],
                }
                for segment in sorted(group.segments, key=lambda item: item.index)
            ],
            "primary_cause": group.cause,
        }

    # ------------------------------------------------------------------
    # Capacity, topology and route search
    # ------------------------------------------------------------------
    def _available_maps(
        self,
        *,
        exclude_group: str | None = None,
        ignore_segments: dict[str, set[int]] | None = None,
    ) -> tuple[dict[str, int | float], dict[str, int | float]]:
        link_used = {link_id: 0 for link_id in self.links}
        station_used = {station_id: 0 for station_id in self.stations}
        ignore_segments = ignore_segments or {}
        for group in self.groups.values():
            if group.id == exclude_group or group.status != "allocated":
                continue
            ignored = ignore_segments.get(group.id, set())
            for segment in group.segments:
                if segment.index in ignored:
                    continue
                for hop in segment.hops:
                    link_used[hop.link_id] += hop.allocation
            group_stations: set[str] = set()
            for segment in group.segments:
                if segment.index in ignored:
                    continue
                group_stations.update(segment.path_stations)
            for station_id in group_stations:
                station_used[station_id] += group.spec.length
        link_avail = {
            link_id: max(float(link.capacity) - float(link_used.get(link_id, 0)), 0.0)
            for link_id, link in self.links.items()
        }
        station_avail = {
            station_id: max(
                float(spec.relay_limit) - float(station_used.get(station_id, 0)),
                0.0,
            )
            for station_id, spec in self.stations.items()
        }
        return link_avail, station_avail

    def _choose_segment_route(
        self,
        start: str,
        end: str,
        amount: int | float,
        segment_index: int,
        avoid_vertices: set[str],
        avoid_links: set[str],
        link_avail: dict[str, int | float],
        station_avail: dict[str, int | float],
    ) -> tuple[tuple[list[str], list[str]] | None, dict[str, Any] | None]:
        if start == end:
            return None, self._cause(
                "PATH_UNREACHABLE",
                "station",
                start,
                "segment endpoints are identical",
                segment_index=segment_index,
                from_station=start,
                to_station=end,
            )

        healthy_route = self._dijkstra(
            start,
            end,
            avoid_vertices,
            avoid_links,
            require_health=True,
            require_capacity=False,
            link_avail=link_avail,
            station_avail=station_avail,
            amount=amount,
        )
        if healthy_route is None:
            raw_route = self._dijkstra(
                start,
                end,
                avoid_vertices,
                avoid_links,
                require_health=False,
                require_capacity=False,
                link_avail=link_avail,
                station_avail=station_avail,
                amount=amount,
            )
            if raw_route is None:
                return None, self._cause(
                    "PATH_UNREACHABLE",
                    "station",
                    start,
                    f"no route exists from {start} to {end}",
                    segment_index=segment_index,
                    from_station=start,
                    to_station=end,
                )
            nodes, link_ids = raw_route
            for hop_index, link_id in enumerate(link_ids):
                if not self.links[link_id].healthy:
                    return None, self._cause(
                        "LINK_HEALTH_UNQUALIFIED",
                        "link",
                        link_id,
                        f"link {link_id} health is below its required threshold",
                        segment_index=segment_index,
                        from_station=nodes[hop_index],
                        to_station=nodes[hop_index + 1],
                    )
            return None, self._cause(
                "LINK_HEALTH_UNQUALIFIED",
                "link",
                link_ids[0],
                "the only deterministic topology route is not healthy",
                segment_index=segment_index,
                from_station=nodes[0],
                to_station=nodes[1],
            )

        feasible_route = self._dijkstra(
            start,
            end,
            avoid_vertices,
            avoid_links,
            require_health=True,
            require_capacity=True,
            link_avail=link_avail,
            station_avail=station_avail,
            amount=amount,
        )
        if feasible_route is not None:
            return feasible_route, None

        cause = self._first_capacity_failure(
            healthy_route,
            amount,
            segment_index,
            link_avail,
            station_avail,
        )
        return None, cause

    def _dijkstra(
        self,
        start: str,
        end: str,
        avoid_vertices: set[str],
        avoid_links: set[str],
        *,
        require_health: bool,
        require_capacity: bool,
        link_avail: dict[str, int | float],
        station_avail: dict[str, int | float],
        amount: int | float,
    ) -> tuple[list[str], list[str]] | None:
        if start == end:
            return [start], []
        if start not in self.stations or end not in self.stations:
            return None
        if (
            require_capacity
            and float(station_avail.get(start, 0)) + EPSILON < float(amount)
        ):
            return None

        best: dict[str, tuple[float, int, tuple[str, ...], tuple[str, ...]]] = {
            start: (0.0, 0, (start,), ())
        }
        heap: list[
            tuple[
                float,
                int,
                tuple[str, ...],
                str,
                tuple[str, ...],
            ]
        ] = [(0.0, 0, (start,), start, ())]

        while heap:
            delay, hop_count, node_path, node, link_path = heapq.heappop(heap)
            if node == end:
                return list(node_path), list(link_path)
            current = best.get(node)
            if current is None or current[0:3] != (delay, hop_count, node_path):
                continue
            for link_id, next_station in self.adjacency.get(node, []):
                if link_id in avoid_links:
                    continue
                if next_station in avoid_vertices and next_station != end:
                    continue
                link = self.links[link_id]
                if require_health and not link.healthy:
                    continue
                if (
                    require_capacity
                    and float(link_avail.get(link_id, 0)) + EPSILON
                    < float(amount)
                ):
                    continue
                if (
                    require_capacity
                    and float(station_avail.get(next_station, 0)) + EPSILON
                    < float(amount)
                ):
                    continue
                next_delay = delay + float(link.spec.delay)
                next_hops = hop_count + 1
                next_nodes = node_path + (next_station,)
                next_links = link_path + (link_id,)
                candidate = (next_delay, next_hops, next_nodes, next_links)
                previous = best.get(next_station)
                if previous is None or candidate < previous:
                    best[next_station] = candidate
                    heapq.heappush(
                        heap,
                        (
                            next_delay,
                            next_hops,
                            next_nodes,
                            next_station,
                            next_links,
                        ),
                    )
        return None

    def _first_capacity_failure(
        self,
        route: tuple[list[str], list[str]],
        amount: int | float,
        segment_index: int,
        link_avail: dict[str, int | float],
        station_avail: dict[str, int | float],
    ) -> dict[str, Any]:
        nodes, link_ids = route
        start = nodes[0]
        if float(station_avail.get(start, 0)) + EPSILON < float(amount):
            return self._cause(
                "CAPACITY_INSUFFICIENT",
                "station",
                start,
                f"station {start} relay capacity is insufficient",
                segment_index=segment_index,
                from_station=start,
                to_station=nodes[-1],
            )
        for hop_index, link_id in enumerate(link_ids):
            if float(link_avail.get(link_id, 0)) + EPSILON < float(amount):
                return self._cause(
                    "CAPACITY_INSUFFICIENT",
                    "link",
                    link_id,
                    f"link {link_id} has insufficient remaining capacity",
                    segment_index=segment_index,
                    from_station=nodes[hop_index],
                    to_station=nodes[hop_index + 1],
                )
            station_id = nodes[hop_index + 1]
            if float(station_avail.get(station_id, 0)) + EPSILON < float(amount):
                return self._cause(
                    "CAPACITY_INSUFFICIENT",
                    "station",
                    station_id,
                    f"station {station_id} relay capacity is insufficient",
                    segment_index=segment_index,
                    from_station=nodes[hop_index],
                    to_station=nodes[hop_index + 1],
                )
        return self._cause(
            "CAPACITY_INSUFFICIENT",
            "station",
            start,
            "capacity-aware routing failed",
            segment_index=segment_index,
            from_station=start,
            to_station=nodes[-1],
        )

    def _cause(
        self,
        code: str,
        location_type: str,
        location_id: str,
        message: str,
        *,
        segment_index: int | None = None,
        from_station: str | None = None,
        to_station: str | None = None,
    ) -> dict[str, Any]:
        return {
            "code": code,
            "location_type": location_type,
            "location_id": location_id,
            "link_id": location_id if location_type == "link" else None,
            "station_id": location_id if location_type == "station" else None,
            "segment_index": segment_index,
            "from_station": from_station,
            "to_station": to_station,
            "message": message,
        }

    def _segments_form_valid_path(
        self, segments: Iterable[SegmentState], group: GroupSpec
    ) -> bool:
        ordered = sorted(segments, key=lambda item: item.index)
        plan = self._segment_plan(group)
        if len(ordered) != len(plan):
            return False
        nodes: list[str] = []
        for index, segment in enumerate(ordered):
            if segment.index != index:
                return False
            if (segment.required_from, segment.required_to) != plan[index]:
                return False
            segment_nodes = segment.path_stations
            if len(segment_nodes) < 2:
                return False
            if segment_nodes[0] != segment.required_from:
                return False
            if segment_nodes[-1] != segment.required_to:
                return False
            if nodes:
                if nodes[-1] != segment_nodes[0]:
                    return False
                nodes.extend(segment_nodes[1:])
            else:
                nodes.extend(segment_nodes)
        if not nodes or nodes[0] != group.source or nodes[-1] != group.destination:
            return False
        return len(nodes) == len(set(nodes))

    # ------------------------------------------------------------------
    # Event processing
    # ------------------------------------------------------------------
    def _retry_deferred(
        self,
        *,
        only_groups: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        groups = [
            group
            for group in self.groups.values()
            if group.status == "deferred"
            and (only_groups is None or group.id in only_groups)
        ]
        groups.sort(key=lambda group: (-group.spec.priority, group.id))
        results = []
        for group in groups:
            results.append(self._attempt_group(group))
        return results

    def _group_affected(
        self, link_id: str
    ) -> list[tuple[GroupState, list[int], list[dict[str, Any]]]]:
        impacted = []
        for group in self.groups.values():
            if group.status != "allocated":
                continue
            segment_indexes: list[int] = []
            old_allocations: list[dict[str, Any]] = []
            for segment in group.segments:
                matching = [
                    hop for hop in segment.hops if hop.link_id == link_id
                ]
                if matching:
                    segment_indexes.append(segment.index)
                    old_allocations.append(
                        {
                            "segment_index": segment.index,
                            "from_station": segment.required_from,
                            "to_station": segment.required_to,
                            "hops": [hop.to_dict() for hop in segment.hops],
                        }
                    )
            if segment_indexes:
                impacted.append(
                    (group, sorted(set(segment_indexes)), old_allocations)
                )
        impacted.sort(key=lambda item: (-item[0].spec.priority, item[0].id))
        return impacted

    def _reroute_affected_segments(
        self,
        group: GroupState,
        affected_indexes: list[int],
        event: EventSpec,
        ignore_segments: dict[str, set[int]] | None = None,
    ) -> dict[str, Any]:
        group.touched_links.add(event.link_id)
        plan = self._segment_plan(group.spec)
        link_avail, station_avail = self._available_maps(
            exclude_group=group.id,
            ignore_segments=ignore_segments,
        )
        old_segments = {
            segment.index: segment
            for segment in group.segments
        }
        fixed_segments = {
            index: segment
            for index, segment in old_segments.items()
            if index not in set(affected_indexes)
        }
        fixed_vertices: set[str] = set()
        fixed_links: set[str] = set()
        for segment in fixed_segments.values():
            fixed_vertices.update(segment.path_stations)
            fixed_links.update(hop.link_id for hop in segment.hops)

        replacements: dict[int, SegmentState] = {}
        new_vertices: set[str] = set()
        new_links: set[str] = set()
        mandatory = group.spec.station_sequence or [
            group.spec.source,
            group.spec.destination,
        ]
        for index in sorted(affected_indexes):
            required_from, required_to = plan[index]
            forbidden = set(mandatory) - {required_from, required_to}
            forbidden.update(fixed_vertices - {required_from, required_to})
            forbidden.update(new_vertices - {required_from})
            route, cause = self._choose_segment_route(
                required_from,
                required_to,
                group.spec.length,
                index,
                forbidden,
                fixed_links | new_links,
                link_avail,
                station_avail,
            )
            if route is None:
                group.status = "deferred"
                group.segments = []
                group.cause = cause
                group.deferred_at = event.time
                group.touched_links.add(event.link_id)
                return {
                    "group_id": group.id,
                    "affected_segment_indexes": sorted(affected_indexes),
                    "status": "deferred",
                    "primary_cause": cause,
                    "segments": [],
                }
            nodes, link_ids = route
            replacements[index] = SegmentState(
                index=index,
                required_from=required_from,
                required_to=required_to,
                hops=[
                    HopState(
                        link_id=link_id,
                        from_station=nodes[hop_index],
                        to_station=nodes[hop_index + 1],
                        allocation=group.spec.length,
                    )
                    for hop_index, link_id in enumerate(link_ids)
                ],
            )
            new_vertices.update(nodes)
            new_links.update(link_ids)

        combined = dict(fixed_segments)
        combined.update(replacements)
        new_segments = [combined[index] for index in sorted(combined)]
        if not self._segments_form_valid_path(new_segments, group.spec):
            cause = self._cause(
                "PATH_UNREACHABLE",
                "station",
                group.spec.source,
                "local segment rebuild would introduce a cycle or endpoint mismatch",
                segment_index=sorted(affected_indexes)[0],
                from_station=plan[sorted(affected_indexes)[0]][0],
                to_station=plan[sorted(affected_indexes)[0]][1],
            )
            group.status = "deferred"
            group.segments = []
            group.cause = cause
            group.deferred_at = event.time
            return {
                "group_id": group.id,
                "affected_segment_indexes": sorted(affected_indexes),
                "status": "deferred",
                "primary_cause": cause,
                "segments": [],
            }

        group.status = "allocated"
        group.segments = new_segments
        group.cause = None
        group.deferred_at = None
        return {
            "group_id": group.id,
            "affected_segment_indexes": sorted(affected_indexes),
            "status": "reallocated",
            "primary_cause": None,
            "segments": [
                {
                    "segment_index": segment.index,
                    "from_station": segment.required_from,
                    "to_station": segment.required_to,
                    "path_stations": segment.path_stations,
                    "hops": [hop.to_dict() for hop in segment.hops],
                }
                for segment in new_segments
                if segment.index in set(affected_indexes)
            ],
        }

    def advance_event(
        self, event_value: EventSpec | dict[str, Any]
    ) -> dict[str, Any]:
        if self.finalized:
            raise BusinessError(
                make_error(
                    "PROJECT_ALREADY_FINALIZED",
                    "project has already been finalized",
                    "project_id",
                ),
                status_code=409,
            )
        event = _event_spec(event_value)
        if float(event.time) < float(self.current_time) - EPSILON:
            raise BusinessError(
                make_error(
                    "EVENT_OUT_OF_ORDER",
                    f"event {event.id} is earlier than the current logical time",
                    "events",
                    details={
                        "event_id": event.id,
                        "event_time": event.time,
                        "current_time": self.current_time,
                    },
                ),
                status_code=409,
            )
        if event.link_id not in self.links:
            raise BusinessError(
                make_error(
                    "EVENT_LINK_NOT_FOUND",
                    f"event references unknown link {event.link_id}",
                    "events.link_id",
                    details={"event_id": event.id, "link_id": event.link_id},
                )
            )
        self.current_time = event.time
        admission = self._admit_until(event.time)
        link = self.links[event.link_id]
        before = {
            "link_id": link.id,
            "healthy": link.healthy,
            "health": link.health,
            "capacity": link.capacity,
        }
        affected_records: list[dict[str, Any]] = []
        local_rebuilds: list[dict[str, Any]] = []
        retries: list[dict[str, Any]] = []

        if event.kind == "interrupt":
            link.health = event.health
            link.healthy = False
            impacted = self._group_affected(event.link_id)
            pending_ignored = {
                group.id: set(indexes) for group, indexes, _ in impacted
            }
            for group, indexes, old_allocations in impacted:
                affected_records.append(
                    {
                        "group_id": group.id,
                        "priority": group.spec.priority,
                        "segment_indexes": indexes,
                        "old_segments": old_allocations,
                    }
                )
                local_rebuilds.append(
                    self._reroute_affected_segments(
                        group,
                        indexes,
                        event,
                        ignore_segments={
                            group_id: segment_indexes
                            for group_id, segment_indexes in pending_ignored.items()
                            if group_id != group.id
                        },
                    )
                )
                pending_ignored.pop(group.id, None)
            retries = self._retry_deferred()
        else:
            link.health = event.health
            link.healthy = float(event.health) + EPSILON >= float(
                link.spec.health_threshold
            )
            candidates = {
                group.id
                for group in self.groups.values()
                if group.status == "deferred"
                and (
                    event.link_id in group.touched_links
                    or (
                        group.cause is not None
                        and group.cause.get("link_id") == event.link_id
                    )
                )
            }
            retries = self._retry_deferred()
            local_rebuilds = [
                {
                    "group_id": result["group_id"],
                    "affected_segment_indexes": [
                        item["segment_index"]
                        for item in result.get("segments", [])
                    ],
                    "status": "resumed" if result["status"] == "allocated" else "deferred",
                    "primary_cause": result.get("primary_cause"),
                    "segments": result.get("segments", []),
                }
                for result in retries
                if result["group_id"] in candidates
            ]

        after = {
            "link_id": link.id,
            "healthy": link.healthy,
            "health": link.health,
            "capacity": link.capacity,
            "remaining_capacity": 0
            if not link.healthy
            else _clean_number(
                max(
                    float(link.capacity)
                    - float(self._available_maps()[0][link.id]),
                    0.0,
                )
            ),
        }
        event_dict = event.to_dict()
        self.applied_events.append(event_dict)
        ledger = self.ledger()
        deferred_this_event: dict[str, dict[str, Any]] = {
            item["group_id"]: item for item in admission["deferred"]
        }
        for item in local_rebuilds:
            if item.get("status") == "deferred":
                group = self.groups[item["group_id"]]
                deferred_this_event[group.id] = self._result_for_group(group)
        for item in retries:
            if item.get("status") == "deferred":
                group = self.groups[item["group_id"]]
                deferred_this_event[group.id] = self._result_for_group(group)
        step = {
            "event_seq": len(self.applied_events),
            "event": event_dict,
            "logical_time": event.time,
            "link_before": before,
            "link_after": after,
            "admission": admission,
            "affected": affected_records,
            "affected_segment_indexes": {
                record["group_id"]: record["segment_indexes"]
                for record in affected_records
            },
            "local_rebuilds": local_rebuilds,
            "retries": retries,
            "deferred": [
                item
                for item in sorted(
                    deferred_this_event.values(),
                    key=lambda entry: (-entry["priority"], entry["group_id"]),
                )
            ],
            "all_deferred": ledger["deferred"],
            "unreachable": ledger["unreachable"],
            "ledger_digest": ledger_digest(ledger),
            "ledger": ledger,
        }
        self.steps.append(step)
        return step

    def finalize(self) -> dict[str, Any]:
        if self.finalized:
            return self.snapshot()
        future = [
            group.spec.arrival_time
            for group in self.groups.values()
            if not group.admitted
        ]
        self._admit_until(max(future) if future else self.current_time)
        self._retry_deferred()
        for group in self.groups.values():
            if group.status == "deferred":
                group.status = "unreachable"
        self.finalized = True
        return self.snapshot()

    # ------------------------------------------------------------------
    # Ledger generation
    # ------------------------------------------------------------------
    def ledger(self) -> dict[str, Any]:
        link_used = {link_id: 0 for link_id in self.links}
        station_used = {station_id: 0 for station_id in self.stations}
        active_groups = [
            group
            for group in self.groups.values()
            if group.status == "allocated"
        ]
        active_groups.sort(key=lambda group: group.id)

        for group in active_groups:
            for segment in group.segments:
                for hop in segment.hops:
                    link_used[hop.link_id] += hop.allocation
            for station_id in set(group.path_stations()):
                station_used[station_id] += group.spec.length

        link_remaining = {
            link_id: (
                0
                if not link.healthy
                else _clean_number(
                    max(float(link.capacity) - float(link_used[link_id]), 0.0)
                )
            )
            for link_id, link in self.links.items()
        }
        station_remaining = {
            station_id: _clean_number(
                max(
                    float(spec.relay_limit) - float(station_used[station_id]),
                    0.0,
                )
            )
            for station_id, spec in self.stations.items()
        }

        per_link_cursor = {
            link_id: float(link.capacity) for link_id, link in self.links.items()
        }
        per_station_cursor = {
            station_id: float(spec.relay_limit)
            for station_id, spec in self.stations.items()
        }
        group_entries: list[dict[str, Any]] = []
        for group in sorted(self.groups.values(), key=lambda item: item.id):
            station_after_for_group: dict[str, float] = {}
            if group.status == "allocated":
                path_stations = group.path_stations()
                for station_id in path_stations:
                    per_station_cursor[station_id] -= float(group.spec.length)
                for station_id in path_stations:
                    station_after_for_group[station_id] = _clean_number(
                        max(per_station_cursor[station_id], 0.0)
                    )

            segment_entries = []
            for segment in sorted(group.segments, key=lambda item: item.index):
                hop_entries = []
                for hop_index, hop in enumerate(segment.hops):
                    link = self.links[hop.link_id]
                    if link.healthy:
                        before = max(per_link_cursor[hop.link_id], 0.0)
                        per_link_cursor[hop.link_id] -= float(hop.allocation)
                        after = max(per_link_cursor[hop.link_id], 0.0)
                    else:
                        before = 0.0
                        after = 0.0
                    hop_entries.append(
                        {
                            "hop_index": hop_index,
                            "link_id": hop.link_id,
                            "from_station": hop.from_station,
                            "to_station": hop.to_station,
                            "allocation": hop.allocation,
                            "link_capacity": link.capacity,
                            "link_remaining_before": _clean_number(before),
                            "link_remaining_after": _clean_number(after),
                            "link_remaining_capacity": link_remaining[hop.link_id],
                            "from_station_remaining": station_after_for_group.get(
                                hop.from_station, station_remaining[hop.from_station]
                            ),
                            "to_station_remaining": station_after_for_group.get(
                                hop.to_station, station_remaining[hop.to_station]
                            ),
                        }
                    )
                segment_entries.append(
                    {
                        "segment_index": segment.index,
                        "from_station": segment.required_from,
                        "to_station": segment.required_to,
                        "path_stations": segment.path_stations,
                        "allocated": (
                            segment.hops[0].allocation if segment.hops else 0
                        ),
                        "hops": hop_entries,
                    }
                )
            group_entries.append(
                {
                    "group_id": group.id,
                    "status": group.status,
                    "priority": group.spec.priority,
                    "length": group.spec.length,
                    "source": group.spec.source,
                    "destination": group.spec.destination,
                    "arrival_time": group.spec.arrival_time,
                    "station_sequence": group.path_stations(),
                    "segments": segment_entries,
                    "planned_segments": [
                        {
                            "segment_index": index,
                            "from_station": pair[0],
                            "to_station": pair[1],
                        }
                        for index, pair in enumerate(
                            self._segment_plan(group.spec)
                        )
                    ],
                    "primary_cause": group.cause,
                }
            )

        link_entries = [
            {
                "link_id": link_id,
                "source": link.spec.source,
                "target": link.spec.target,
                "capacity": link.capacity,
                "used_capacity": link_used[link_id],
                "remaining_capacity": link_remaining[link_id],
                "delay": link.spec.delay,
                "health_threshold": link.spec.health_threshold,
                "health": link.health,
                "healthy": link.healthy,
            }
            for link_id, link in sorted(self.links.items())
        ]
        station_entries = [
            {
                "station_id": station_id,
                "relay_limit": spec.relay_limit,
                "used_capacity": station_used[station_id],
                "remaining_capacity": station_remaining[station_id],
            }
            for station_id, spec in sorted(self.stations.items())
        ]
        deferred = [
            self._result_for_group(group)
            for group in sorted(
                (
                    item
                    for item in self.groups.values()
                    if item.status == "deferred"
                ),
                key=lambda item: (-item.spec.priority, item.id),
            )
        ]
        unreachable = [
            self._result_for_group(group)
            for group in sorted(
                (
                    item
                    for item in self.groups.values()
                    if item.status == "unreachable"
                ),
                key=lambda item: item.id,
            )
        ]
        return {
            "project_id": self.project.project_id,
            "logical_time": self.current_time,
            "directed": self.project.directed,
            "finalized": self.finalized,
            "applied_event_ids": [event["id"] for event in self.applied_events],
            "event_count": len(self.applied_events),
            "groups": group_entries,
            "links": link_entries,
            "stations": station_entries,
            "deferred": deferred,
            "unreachable": unreachable,
            "summary": {
                "group_count": len(self.groups),
                "allocated_count": len(active_groups),
                "deferred_count": len(deferred),
                "unreachable_count": len(unreachable),
            },
            "policy": {
                "allocation": "whole_group_only",
                "competition_order": "priority_desc_then_group_id_asc",
                "route_order": "delay_asc_then_hops_asc_then_station_ids",
            },
        }

    def snapshot(self) -> dict[str, Any]:
        ledger = self.ledger()
        return {
            "project_id": self.project.project_id,
            "logical_time": self.current_time,
            "finalized": self.finalized,
            "applied_event_ids": [event["id"] for event in self.applied_events],
            "ledger_digest": ledger_digest(ledger),
            "ledger": ledger,
        }


def ledger_digest(ledger: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(
        canonical_json(ledger).encode("utf-8")
    ).hexdigest()


def replay(
    project: ProjectSpec,
    events: Iterable[EventSpec | dict[str, Any]],
    *,
    finalize: bool,
) -> Simulation:
    simulation = Simulation(project)
    for event in events:
        simulation.advance_event(event)
    if finalize:
        simulation.finalize()
    return simulation


def _segment_signature(
    group: dict[str, Any], segment_index: int
) -> list[tuple[str, Any]]:
    for segment in group.get("segments", []):
        if segment.get("segment_index") == segment_index:
            return [
                (hop.get("link_id"), hop.get("allocation"))
                for hop in segment.get("hops", [])
            ]
    return []


def compare_ledgers(
    incremental: dict[str, Any],
    full_rebuild: dict[str, Any],
) -> dict[str, Any]:
    inc_groups = {
        group["group_id"]: group for group in incremental.get("groups", [])
    }
    full_groups = {
        group["group_id"]: group for group in full_rebuild.get("groups", [])
    }
    all_group_ids = sorted(set(inc_groups) | set(full_groups))

    first: dict[str, Any] | None = None
    for group_id in all_group_ids:
        inc_group = inc_groups.get(group_id, {})
        full_group = full_groups.get(group_id, {})
        inc_status = inc_group.get("status")
        full_status = full_group.get("status")
        if inc_status != full_status:
            first = {
                "group_id": group_id,
                "segment_index": None,
                "hop_index": None,
                "link_id": None,
                "incremental_allocation": None,
                "full_rebuild_allocation": None,
                "incremental_status": inc_status,
                "full_rebuild_status": full_status,
                "reason": "group_status_mismatch",
            }
            break
        inc_path = inc_group.get("station_sequence") or []
        full_path = full_group.get("station_sequence") or []
        if inc_path != full_path:
            first = {
                "group_id": group_id,
                "segment_index": 0,
                "hop_index": None,
                "link_id": None,
                "incremental_allocation": None,
                "full_rebuild_allocation": None,
                "incremental_path": inc_path,
                "full_rebuild_path": full_path,
                "reason": "group_path_mismatch",
            }
            break
        inc_plan = inc_group.get("planned_segments") or []
        full_plan = full_group.get("planned_segments") or []
        segment_count = max(len(inc_plan), len(full_plan))
        mismatch = False
        for segment_index in range(segment_count):
            inc_signature = _segment_signature(inc_group, segment_index)
            full_signature = _segment_signature(full_group, segment_index)
            if inc_signature == full_signature:
                continue
            max_hops = max(len(inc_signature), len(full_signature))
            for hop_index in range(max_hops):
                inc_hop = (
                    inc_signature[hop_index]
                    if hop_index < len(inc_signature)
                    else (None, None)
                )
                full_hop = (
                    full_signature[hop_index]
                    if hop_index < len(full_signature)
                    else (None, None)
                )
                if inc_hop == full_hop:
                    continue
                first = {
                    "group_id": group_id,
                    "segment_index": segment_index,
                    "hop_index": hop_index,
                    "link_id": inc_hop[0] or full_hop[0],
                    "incremental_link_id": inc_hop[0],
                    "full_rebuild_link_id": full_hop[0],
                    "incremental_allocation": inc_hop[1],
                    "full_rebuild_allocation": full_hop[1],
                    "incremental_status": inc_status,
                    "full_rebuild_status": full_status,
                    "reason": "hop_allocation_or_link_mismatch",
                }
                break
            if first is not None:
                mismatch = True
                break
        if mismatch:
            break

    consistent = first is None
    return {
        "consistent": consistent,
        "first_divergence": first,
        "incremental_ledger_digest": ledger_digest(incremental),
        "full_rebuild_ledger_digest": ledger_digest(full_rebuild),
        "compared_group_count": len(all_group_ids),
        "compared_at_time": incremental.get("logical_time"),
        "incremental_event_count": incremental.get("event_count"),
        "full_rebuild_event_count": full_rebuild.get("event_count"),
        "incremental_finalized": incremental.get("finalized"),
        "full_rebuild_finalized": full_rebuild.get("finalized"),
    }
