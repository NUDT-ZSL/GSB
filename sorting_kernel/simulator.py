"""Deterministic logical-time simulation kernel.

The engine is event-driven and uses :class:`fractions.Fraction` internally.
All ordering keys are explicit and tie-broken by stable ids, so the same
scenario produces identical moments on repeated runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from .diagnostics import build_diagnostics
from .model import (
    Edge,
    MaintenanceEvent,
    Package,
    Scenario,
    format_time,
)
from .routing import Route, find_shortest_path, select_alternative_sort


@dataclass
class CongestionInterval:
    id: str
    resource_type: str
    resource_id: str
    node_id: str | None
    device_id: str | None
    capacity: int
    start_time: Fraction
    end_time: Fraction | None = None
    peak_backlog: int = 0
    peak_in_transit: int = 0
    peak_queue: int = 0
    peak_time: Fraction | None = None
    involved_package_ids: set[str] = field(default_factory=set)
    peak_queue_package_ids: list[str] = field(default_factory=list)
    status: str = "active"

    def finalize(self, end_time: Fraction) -> None:
        self.end_time = end_time
        self.status = "resolved"

    @property
    def duration(self) -> Fraction | None:
        if self.end_time is None:
            return None
        return self.end_time - self.start_time

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "node_id": self.node_id,
            "device_id": self.device_id,
            "capacity": self.capacity,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration": self.duration,
            "peak_backlog": self.peak_backlog,
            "peak_in_transit": self.peak_in_transit,
            "peak_queue": self.peak_queue,
            "peak_time": self.peak_time,
            "queue_package_ids_at_peak": list(self.peak_queue_package_ids),
            "involved_package_ids": sorted(self.involved_package_ids),
            "status": self.status,
        }


@dataclass
class SimulationResult:
    scenario: Scenario
    packages: list[dict[str, Any]]
    congestion_intervals: list[CongestionInterval]
    failure_impacts: list[dict[str, Any]]
    diagnostics: dict[str, Any]
    congestion_chains: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.scenario.name,
            "seed": self.scenario.seed,
            "packages": self.packages,
            "trajectories": self.packages,
            "congestion_intervals": [interval.to_dict() for interval in self.congestion_intervals],
            "congestion_chains": self.congestion_chains,
            "failure_impacts": self.failure_impacts,
            "diagnostics": self.diagnostics,
        }


class _RuntimePackage:
    def __init__(self, package: Package, original_route: Route):
        self.pkg = package
        self.state = "pending"
        self.current_node = package.origin
        self.target_node = package.destination
        self.original_route = original_route
        self.route: list[str] = list(original_route.edge_ids)
        self.route_nodes: list[str] = list(original_route.node_ids)
        self.next_index = 0
        self.pending_edge_id: str | None = None
        self.edge_request_time: Fraction | None = None
        self.current_edge_id: str | None = None
        self.queue_enter_time: Fraction | None = None
        self.device_id: str | None = None
        self.current_node_record: dict[str, Any] | None = None
        self.completed = False
        self.completion_time: Fraction | None = None
        self.final_node: str | None = None
        self.final_device_id: str | None = None
        self.final_alternative_device_id: str | None = None
        self.affected_event_ids: set[str] = set()
        self.trace: dict[str, list[dict[str, Any]]] = {
            "legs": [],
            "node_visits": [],
            "decisions": [],
        }


class SimulationEngine:
    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self.now = min((package.release_time for package in scenario.packages), default=Fraction(0))
        self.packages: dict[str, _RuntimePackage] = {}
        for package in scenario.packages:
            route = find_shortest_path(scenario.edges, package.origin, package.destination)
            if route is None:  # validation normally prevents this
                raise ValueError(f"包裹 {package.id} 不存在可达路径")
            self.packages[package.id] = _RuntimePackage(package, route)

        self.edge_active: dict[str, list[dict[str, Any]]] = {edge_id: [] for edge_id in scenario.edges}
        self.edge_waiters: dict[str, list[str]] = {edge_id: [] for edge_id in scenario.edges}
        self.device_queues: dict[str, list[str]] = {
            device.id: [] for device in scenario.device_list()
        }
        self.device_current: dict[str, dict[str, Any] | None] = {
            device.id: None for device in scenario.device_list()
        }
        self.processed_boundaries: set[tuple[str, str]] = set()
        self.congestion_active: dict[tuple[str, str], CongestionInterval] = {}
        self.congestion_intervals: list[CongestionInterval] = []
        self.congestion_seq = 0
        self.impact_records: list[dict[str, Any]] = []

    def run(self) -> SimulationResult:
        while True:
            next_time = self._next_event_time()
            if next_time is None:
                break
            self.now = next_time
            self._process_time(self.now)
            self._pump_edges(self.now)
            self._pump_devices(self.now)
            self._update_congestion(self.now)

        self._close_all_congestion(self.now)
        self._ensure_all_completed()
        packages = [self._package_result(runtime) for runtime in self.packages.values()]
        impacts = self._build_failure_impacts()
        chains = classify_congestion_chains(self.scenario, self.congestion_intervals, packages)
        result = SimulationResult(
            scenario=self.scenario,
            packages=packages,
            congestion_intervals=self.congestion_intervals,
            failure_impacts=impacts,
            diagnostics={},
            congestion_chains=chains,
        )
        result.diagnostics = build_diagnostics(result)
        return result

    # ------------------------------------------------------------------ time

    def _next_event_time(self) -> Fraction | None:
        candidates: list[Fraction] = []
        for runtime in self.packages.values():
            if runtime.state == "pending":
                candidates.append(runtime.pkg.release_time)
        for traversals in self.edge_active.values():
            for traversal in traversals:
                candidates.append(traversal["exit_time"])
        for current in self.device_current.values():
            if current is not None:
                candidates.append(current["end_time"])
        for event in self.scenario.events:
            for boundary, time in (("start", event.start), ("end", event.end)):
                key = (event.id, boundary)
                if key not in self.processed_boundaries:
                    candidates.append(time)
        return min(candidates, default=None)

    def _process_time(self, now: Fraction) -> None:
        self._process_releases(now)
        self._process_device_completions(now)
        self._process_edge_exits(now)
        self._process_outage_boundaries(now)

    def _process_releases(self, now: Fraction) -> None:
        for runtime in sorted(self.packages.values(), key=lambda item: item.pkg.id):
            if runtime.state != "pending" or runtime.pkg.release_time != now:
                continue
            runtime.state = "at_origin"
            self._record_node_arrival(runtime, runtime.pkg.origin, now)
            self._advance_from_node(runtime, now)

    def _process_device_completions(self, now: Fraction) -> None:
        for device_id in sorted(self.device_current):
            current = self.device_current[device_id]
            if current is None or current["end_time"] != now:
                continue
            runtime = self.packages[current["package_id"]]
            runtime.state = "completed"
            runtime.completed = True
            runtime.completion_time = now
            runtime.final_node = self.scenario.device_by_id(device_id).node_id
            runtime.final_device_id = device_id
            record = runtime.current_node_record
            if record is not None:
                record["sort_complete"] = now
            self.device_current[device_id] = None

    def _process_edge_exits(self, now: Fraction) -> None:
        exits: list[tuple[str, dict[str, Any]]] = []
        for edge_id, traversals in self.edge_active.items():
            for traversal in list(traversals):
                if traversal["exit_time"] == now:
                    exits.append((edge_id, traversal))
        exits.sort(key=lambda item: (item[0], item[1]["package_id"]))
        for edge_id, traversal in exits:
            traversals = self.edge_active[edge_id]
            if traversal in traversals:
                traversals.remove(traversal)
            runtime = self.packages[traversal["package_id"]]
            edge = self.scenario.edges[edge_id]
            runtime.current_edge_id = None
            runtime.state = "at_node"
            runtime.current_node = edge.target
            self._record_node_arrival(runtime, edge.target, now)
            self._advance_from_node(runtime, now)

    def _process_outage_boundaries(self, now: Fraction) -> None:
        boundary_actions: list[tuple[int, str, MaintenanceEvent, str]] = []
        for event in self.scenario.events:
            start_key = (event.id, "start")
            end_key = (event.id, "end")
            if event.start == now and start_key not in self.processed_boundaries:
                boundary_actions.append((1, event.id, event, "start"))
                self.processed_boundaries.add(start_key)
            if event.end == now and end_key not in self.processed_boundaries:
                boundary_actions.append((0, event.id, event, "end"))
                self.processed_boundaries.add(end_key)
        boundary_actions.sort(key=lambda item: (item[0], item[1]))
        for _order, _event_id, event, kind in boundary_actions:
            if kind == "start":
                self._start_outage(event, now)
            else:
                self._end_outage(event, now)

    # ------------------------------------------------------------- node moves

    def _record_node_arrival(self, runtime: _RuntimePackage, node_id: str, now: Fraction) -> dict[str, Any]:
        record = {
            "node_id": node_id,
            "arrival_time": now,
            "departure_time": None,
            "transfer_wait": None,
            "device_id": None,
            "queue_enter_time": None,
            "sort_start_time": None,
            "sort_complete_time": None,
            "queue_wait": None,
            "decision": None,
        }
        runtime.trace["node_visits"].append(record)
        runtime.current_node_record = record
        return record

    def _advance_from_node(self, runtime: _RuntimePackage, now: Fraction) -> None:
        node_id = runtime.current_node
        node = self.scenario.nodes.get(node_id)
        device = node.device if node else None

        if device is not None and node_id == runtime.target_node:
            if self._is_device_down(device.id, now):
                self._reroute_for_outage(
                    runtime,
                    event=None,
                    now=now,
                    trigger="arrival_during_outage",
                    failed_device_id=device.id,
                )
                return
            self._enqueue_device(runtime, device, now)
            return

        if runtime.next_index >= len(runtime.route):
            runtime.state = "completed"
            runtime.completed = True
            runtime.completion_time = now
            runtime.final_node = node_id
            return

        edge_id = runtime.route[runtime.next_index]
        edge = self.scenario.edges[edge_id]
        if edge.source != node_id:
            raise RuntimeError(
                f"包裹 {runtime.pkg.id} 的路由在节点 {node_id} 与下一边 {edge_id}({edge.source}->{edge.target}) 不衔接"
            )
        runtime.state = "waiting_edge"
        runtime.pending_edge_id = edge_id
        runtime.edge_request_time = now
        if runtime.pkg.id not in self.edge_waiters[edge_id]:
            self.edge_waiters[edge_id].append(runtime.pkg.id)

    def _enter_edge(self, runtime: _RuntimePackage, edge: Edge, now: Fraction) -> None:
        request_time = runtime.edge_request_time if runtime.edge_request_time is not None else now
        wait_time = now - request_time
        exit_time = now + edge.travel_time
        leg = {
            "edge_id": edge.id,
            "edge_index": runtime.next_index + 1,
            "from_node": edge.source,
            "to_node": edge.target,
            "request_time": runtime.edge_request_time,
            "entry_time": now,
            "exit_time": exit_time,
            "travel_time": edge.travel_time,
            "wait_before_entry": wait_time,
        }
        runtime.trace["legs"].append(leg)
        self.edge_active[edge.id].append(
            {"package_id": runtime.pkg.id, "enter_time": now, "exit_time": exit_time}
        )
        runtime.state = "on_edge"
        runtime.current_edge_id = edge.id
        runtime.pending_edge_id = None
        runtime.edge_request_time = None
        runtime.next_index += 1
        if runtime.current_node_record is not None:
            runtime.current_node_record["departure_time"] = now
            arrival = runtime.current_node_record["arrival_time"]
            runtime.current_node_record["transfer_wait"] = now - arrival

    def _pump_edges(self, now: Fraction) -> None:
        for edge_id in sorted(self.scenario.edges):
            edge = self.scenario.edges[edge_id]
            waiters = self.edge_waiters[edge_id]
            while waiters and len(self.edge_active[edge_id]) < edge.capacity:
                package_id = waiters.pop(0)
                runtime = self.packages[package_id]
                if runtime.state != "waiting_edge" or runtime.pending_edge_id != edge_id:
                    continue
                if runtime.next_index >= len(runtime.route) or runtime.route[runtime.next_index] != edge_id:
                    continue
                self._enter_edge(runtime, edge, now)

    # ---------------------------------------------------------- device queue

    def _enqueue_device(self, runtime: _RuntimePackage, device: Any, now: Fraction) -> None:
        self.device_queues[device.id].append(runtime.pkg.id)
        runtime.state = "queued_device"
        runtime.device_id = device.id
        runtime.queue_enter_time = now
        if runtime.current_node_record is not None:
            runtime.current_node_record["device_id"] = device.id
            runtime.current_node_record["queue_enter_time"] = now

    def _pump_devices(self, now: Fraction) -> None:
        for device_id in sorted(self.device_queues):
            device = self.scenario.device_by_id(device_id)
            if device is None or self.device_current[device_id] is not None:
                continue
            if self._is_device_down(device_id, now):
                continue
            queue = self.device_queues[device_id]
            if not queue:
                continue
            chosen_id = self._choose_next_package(device, queue, now)
            if chosen_id is None:
                continue
            # A non-preemptive service operation is not started if it would
            # cross a known outage boundary.  The outage handler then reroutes
            # waiting parcels or leaves them for recovery.
            next_start = self._next_outage_start(device_id, now)
            service_end = now + device.service_time
            if next_start is not None and service_end > next_start:
                continue
            queue.remove(chosen_id)
            runtime = self.packages[chosen_id]
            self.device_current[device_id] = {
                "package_id": chosen_id,
                "start_time": now,
                "end_time": service_end,
            }
            runtime.state = "sorting"
            runtime.device_id = device_id
            if runtime.current_node_record is not None:
                record = runtime.current_node_record
                record["sort_start_time"] = now
                record["sort_complete_time"] = service_end
                queue_enter_time = runtime.queue_enter_time if runtime.queue_enter_time is not None else now
                record["queue_wait"] = now - queue_enter_time

    def _choose_next_package(self, device: Any, queue: list[str], now: Fraction) -> str | None:
        runtimes = [self.packages[package_id] for package_id in queue]

        def key(runtime: _RuntimePackage) -> tuple[Any, ...]:
            package = runtime.pkg
            enqueue = (
                runtime.queue_enter_time
                if runtime.queue_enter_time is not None
                else package.release_time
            )
            if device.queue_mode == "fifo":
                return (Fraction(0), enqueue, package.id)
            if device.queue_mode == "aging":
                waited = now - enqueue
                # device.priority acts as deterministic aging strength.
                urgency_score = package.priority * 10 - waited * device.priority
                return (urgency_score, enqueue, package.id)
            # Strict package priority: 1 is highest.  Device priority is a
            # stable scheduling-class tie modifier for equal package priority
            # and enqueue time; package id remains the final tie breaker.
            return (package.priority, device.priority, enqueue, package.id)

        chosen = min(runtimes, key=key)
        return chosen.pkg.id

    # ------------------------------------------------------------- outages

    def _is_device_down(self, device_id: str, now: Fraction) -> bool:
        return any(
            event.device_id == device_id and event.start <= now < event.end
            for event in self.scenario.events
        )

    def _down_device_ids(self, now: Fraction) -> set[str]:
        return {
            event.device_id
            for event in self.scenario.events
            if event.start <= now < event.end
        }

    def _next_outage_start(self, device_id: str, now: Fraction) -> Fraction | None:
        starts = [
            event.start
            for event in self.scenario.events
            if event.device_id == device_id and event.start > now
        ]
        return min(starts, default=None)

    def _start_outage(self, event: MaintenanceEvent, now: Fraction) -> None:
        device_id = event.device_id
        device = self.scenario.device_by_id(device_id)
        if device is None:
            return

        queued_ids = list(self.device_queues[device_id])
        self.device_queues[device_id].clear()
        for package_id in queued_ids:
            runtime = self.packages[package_id]
            runtime.affected_event_ids.add(event.id)
            self._reroute_for_outage(
                runtime,
                event=event,
                now=now,
                trigger="queued_at_failed_device",
                failed_device_id=device_id,
            )

        for runtime in sorted(self.packages.values(), key=lambda item: item.pkg.id):
            if runtime.completed or runtime.pkg.id in queued_ids:
                continue
            if runtime.target_node != device.node_id:
                continue
            earliest_arrival = self._earliest_target_arrival(runtime)
            if earliest_arrival is not None and earliest_arrival >= event.end:
                # It can only reach the failed port after the outage window;
                # its normal arrival-time check will handle the current state.
                continue
            runtime.affected_event_ids.add(event.id)
            if runtime.state == "on_edge":
                runtime.trace["decisions"].append(
                    {
                        "time": now,
                        "event_id": event.id,
                        "event_type": event.type,
                        "failed_device_id": device_id,
                        "trigger": "observed_while_on_edge",
                        "decision": "reroute_at_arrival",
                        "alternative_device_id": None,
                    }
                )
            elif runtime.state == "waiting_edge" and runtime.pending_edge_id is not None:
                waiter_list = self.edge_waiters[runtime.pending_edge_id]
                if runtime.pkg.id in waiter_list:
                    waiter_list.remove(runtime.pkg.id)
                self._reroute_for_outage(
                    runtime,
                    event=event,
                    now=now,
                    trigger="waiting_upstream_of_failed_device",
                    failed_device_id=device_id,
                )
            elif runtime.state == "pending":
                # Release processing at the same boundary will observe the
                # outage through _advance_from_node.
                runtime.trace["decisions"].append(
                    {
                        "time": now,
                        "event_id": event.id,
                        "event_type": event.type,
                        "failed_device_id": device_id,
                        "trigger": "not_yet_released",
                        "decision": "reroute_at_release",
                        "alternative_device_id": None,
                    }
                )

    def _end_outage(self, event: MaintenanceEvent, now: Fraction) -> None:
        # Queue restoration is handled by packages that could not reroute;
        # the normal device pump resumes them at this boundary.
        for runtime in self.packages.values():
            if (
                runtime.state == "queued_device"
                and runtime.device_id == event.device_id
                and runtime.pkg.id not in self.device_queues[event.device_id]
                and not runtime.completed
            ):
                self.device_queues[event.device_id].append(runtime.pkg.id)

    def _earliest_target_arrival(self, runtime: _RuntimePackage) -> Fraction | None:
        remaining_travel = sum(
            (self.scenario.edges[edge_id].travel_time for edge_id in runtime.route[runtime.next_index:] if edge_id in self.scenario.edges),
            Fraction(0),
        )
        if runtime.state == "on_edge":
            traversal = next(
                (
                    item
                    for traversals in self.edge_active.values()
                    for item in traversals
                    if item["package_id"] == runtime.pkg.id
                ),
                None,
            )
            base_time = traversal["exit_time"] if traversal is not None else self.now
            return base_time + remaining_travel
        if runtime.state == "pending":
            total_route_travel = sum(
                self.scenario.edges[edge_id].travel_time
                for edge_id in runtime.route
                if edge_id in self.scenario.edges
            )
            return runtime.pkg.release_time + total_route_travel
        return self.now + remaining_travel

    def _reroute_for_outage(
        self,
        runtime: _RuntimePackage,
        *,
        event: MaintenanceEvent | None,
        now: Fraction,
        trigger: str,
        failed_device_id: str,
    ) -> None:
        event_id = event.id if event is not None else self._current_event_id(failed_device_id, now)
        if event_id is not None:
            runtime.affected_event_ids.add(event_id)
        previous_pending_edge = runtime.pending_edge_id
        previous_edge_request = runtime.edge_request_time
        unavailable = self._down_device_ids(now)
        choice = select_alternative_sort(
            self.scenario.edges,
            self.scenario.nodes,
            runtime.current_node,
            unavailable_device_ids=unavailable,
            exclude_device_ids={failed_device_id},
        )

        if choice is None:
            decision = {
                "time": now,
                "event_id": event_id,
                "failed_device_id": failed_device_id,
                "trigger": trigger,
                "decision": "wait_for_recovery",
                "alternative_device_id": None,
                "alternative_node_id": None,
                "route_edge_ids": [],
            }
            runtime.trace["decisions"].append(decision)
            failed_device = self.scenario.device_by_id(failed_device_id)
            if failed_device is not None and runtime.current_node == failed_device.node_id:
                runtime.state = "queued_device"
                runtime.device_id = failed_device_id
                if runtime.queue_enter_time is None:
                    runtime.queue_enter_time = now
                if runtime.pkg.id not in self.device_queues[failed_device_id]:
                    self.device_queues[failed_device_id].append(runtime.pkg.id)
                if runtime.current_node_record is not None:
                    runtime.current_node_record["decision"] = "wait_for_recovery"
            else:
                edge_id = runtime.route[runtime.next_index] if runtime.next_index < len(runtime.route) else None
                if edge_id is not None:
                    runtime.state = "waiting_edge"
                    runtime.pending_edge_id = edge_id
                    runtime.edge_request_time = now
                    if runtime.pkg.id not in self.edge_waiters[edge_id]:
                        self.edge_waiters[edge_id].append(runtime.pkg.id)
            return

        alternative_device, route = choice
        runtime.route = list(route.edge_ids)
        runtime.route_nodes = list(route.node_ids)
        runtime.next_index = 0
        runtime.target_node = route.destination
        runtime.final_alternative_device_id = alternative_device.id
        runtime.device_id = None
        runtime.queue_enter_time = None
        runtime.state = "at_node"
        decision = {
            "time": now,
            "event_id": event_id,
            "event_type": event.type if event is not None else None,
            "failed_device_id": failed_device_id,
            "trigger": trigger,
            "decision": "rerouted",
            "alternative_device_id": alternative_device.id,
            "alternative_node_id": route.destination,
            "route_edge_ids": list(route.edge_ids),
            "route_total_time": route.total_time,
        }
        runtime.trace["decisions"].append(decision)
        if runtime.current_node_record is not None:
            runtime.current_node_record["decision"] = "rerouted:" + alternative_device.id
        if not route.edge_ids:
            device = self.scenario.device_for_node(route.destination)
            if device is not None:
                self._enqueue_device(runtime, device, now)
            else:
                self._advance_from_node(runtime, now)
        else:
            self._advance_from_node(runtime, now)
            if (
                route.edge_ids
                and route.edge_ids[0] == previous_pending_edge
                and previous_edge_request is not None
            ):
                # A reroute that keeps the same first conveyor segment must not
                # erase the time the package originally started waiting.
                runtime.edge_request_time = previous_edge_request

    def _current_event_id(self, device_id: str, now: Fraction) -> str | None:
        for event in self.scenario.events:
            if event.device_id == device_id and event.start <= now < event.end:
                return event.id
        return None

    # ---------------------------------------------------------- congestion

    def _resource_counts(self, resource_type: str, resource_id: str) -> tuple[int, int, int, list[str]]:
        if resource_type == "edge":
            traversals = self.edge_active[resource_id]
            waiters = list(self.edge_waiters[resource_id])
            active_ids = [item["package_id"] for item in traversals]
            return len(traversals), len(waiters), len(traversals) + len(waiters), active_ids + waiters
        queue = self.device_queues[resource_id]
        current = self.device_current[resource_id]
        processing = 1 if current is not None else 0
        active_ids = list(queue) + ([current["package_id"]] if current else [])
        return processing, len(queue), processing + len(queue), active_ids

    def _update_congestion(self, now: Fraction) -> None:
        resources: list[tuple[str, str, str | None, str | None, int]] = []
        for edge_id in sorted(self.scenario.edges):
            edge = self.scenario.edges[edge_id]
            resources.append(("edge", edge_id, edge.source, None, edge.capacity))
        for device in sorted(self.scenario.device_list(), key=lambda item: item.id):
            resources.append(("device", device.id, device.node_id, device.id, device.capacity))

        seen_active: set[tuple[str, str]] = set()
        for resource_type, resource_id, node_id, device_id, capacity in resources:
            key = (resource_type, resource_id)
            in_transit, queued, backlog, involved_ids = self._resource_counts(resource_type, resource_id)
            congested = backlog >= capacity
            interval = self.congestion_active.get(key)
            if congested:
                seen_active.add(key)
                if interval is None:
                    self.congestion_seq += 1
                    interval = CongestionInterval(
                        id=f"C{self.congestion_seq:03d}",
                        resource_type=resource_type,
                        resource_id=resource_id,
                        node_id=node_id,
                        device_id=device_id,
                        capacity=capacity,
                        start_time=now,
                    )
                    self.congestion_active[key] = interval
                    self.congestion_intervals.append(interval)
                interval.peak_backlog = max(interval.peak_backlog, backlog)
                interval.peak_in_transit = max(interval.peak_in_transit, in_transit)
                interval.peak_queue = max(interval.peak_queue, queued)
                if backlog > interval.peak_backlog or interval.peak_time is None:
                    interval.peak_time = now
                interval.involved_package_ids.update(involved_ids)
                if queued > interval.peak_queue:
                    interval.peak_queue_package_ids = list(
                        self.edge_waiters[resource_id] if resource_type == "edge" else self.device_queues[resource_id]
                    )
            elif interval is not None:
                interval.finalize(now)
                del self.congestion_active[key]

        for key, interval in list(self.congestion_active.items()):
            if key not in seen_active:
                interval.finalize(now)
                del self.congestion_active[key]

    def _close_all_congestion(self, now: Fraction) -> None:
        for interval in list(self.congestion_active.values()):
            interval.finalize(now)
        self.congestion_active.clear()

    # ------------------------------------------------------------- output

    def _ensure_all_completed(self) -> None:
        unfinished = [
            runtime.pkg.id
            for runtime in self.packages.values()
            if not runtime.completed
        ]
        if unfinished:
            details = []
            for package_id in unfinished:
                runtime = self.packages[package_id]
                details.append(f"{package_id}:{runtime.state}:node={runtime.current_node}")
            raise RuntimeError("推演结束仍有未完成包裹: " + ", ".join(details))

    def _package_result(self, runtime: _RuntimePackage) -> dict[str, Any]:
        package = runtime.pkg
        final_sort_records = [
            record for record in runtime.trace["node_visits"] if record.get("sort_complete_time") is not None
        ]
        sort_start = min((record["sort_start_time"] for record in final_sort_records), default=None)
        sort_complete = max((record["sort_complete_time"] for record in final_sort_records), default=None)
        queue_wait_total = sum(
            record["queue_wait"] for record in runtime.trace["node_visits"] if record.get("queue_wait") is not None
        )
        edge_wait_total = sum(leg["wait_before_entry"] for leg in runtime.trace["legs"])
        delay = None
        is_violation = False
        if package.deadline is not None and runtime.completion_time is not None:
            delay = runtime.completion_time - package.deadline
            is_violation = delay > 0
        final_route_edges = runtime.route
        final_route_nodes = self._route_nodes_from_edges(runtime.current_node, final_route_edges)
        return {
            "id": package.id,
            "arrival_time": package.release_time,
            "release_time": package.release_time,
            "origin": package.origin,
            "destination": package.destination,
            "priority": package.priority,
            "deadline": package.deadline,
            "metadata": package.metadata,
            "status": runtime.state,
            "original_route": runtime.original_route.to_dict(),
            "final_route": {"node_ids": final_route_nodes, "edge_ids": list(final_route_edges)},
            "legs": runtime.trace["legs"],
            "node_visits": runtime.trace["node_visits"],
            "decisions": runtime.trace["decisions"],
            "affected_event_ids": sorted(runtime.affected_event_ids),
            "current_node": runtime.current_node,
            "final_node": runtime.final_node,
            "final_device_id": runtime.final_device_id,
            "alternative_device_id": runtime.final_alternative_device_id,
            "completion_time": runtime.completion_time,
            "sort_start_time": sort_start,
            "sort_complete_time": sort_complete,
            "total_edge_wait": edge_wait_total,
            "total_queue_wait": queue_wait_total,
            "total_wait": edge_wait_total + queue_wait_total,
            "delay": delay,
            "is_violation": is_violation,
        }

    def _route_nodes_from_edges(self, start_node: str, edge_ids: list[str]) -> list[str]:
        nodes = [start_node]
        current = start_node
        for edge_id in edge_ids:
            edge = self.scenario.edges.get(edge_id)
            if edge is None:
                continue
            current = edge.target
            nodes.append(current)
        return nodes

    def _build_failure_impacts(self) -> list[dict[str, Any]]:
        impacts: list[dict[str, Any]] = []
        for runtime in self.packages.values():
            for event_id in sorted(runtime.affected_event_ids):
                event = next((item for item in self.scenario.events if item.id == event_id), None)
                if event is None:
                    continue
                event_decisions = [
                    decision for decision in runtime.trace["decisions"] if decision.get("event_id") == event_id
                ]
                final_decision = event_decisions[-1] if event_decisions else {
                    "decision": "affected_without_explicit_decision",
                    "time": event.start,
                }
                impacts.append(
                    {
                        "event_id": event.id,
                        "event_type": event.type,
                        "device_id": event.device_id,
                        "event_start": event.start,
                        "event_end": event.end,
                        "package_id": runtime.pkg.id,
                        "priority": runtime.pkg.priority,
                        "origin": runtime.pkg.origin,
                        "original_destination": runtime.pkg.destination,
                        "decision": final_decision.get("decision"),
                        "decision_time": final_decision.get("time"),
                        "trigger": final_decision.get("trigger"),
                        "alternative_device_id": final_decision.get("alternative_device_id")
                        or runtime.final_alternative_device_id,
                        "adjusted_completion_time": runtime.completion_time,
                        "sort_device_id": runtime.final_device_id,
                        "delay": (
                            runtime.completion_time - runtime.pkg.deadline
                            if runtime.pkg.deadline is not None and runtime.completion_time is not None
                            else None
                        ),
                        "decision_trace": event_decisions,
                    }
                )
        impacts.sort(key=lambda item: (item["event_start"], item["device_id"], item["decision_time"] or Fraction(0), item["package_id"]))
        return impacts


def classify_congestion_chains(
    scenario: Scenario,
    intervals: list[CongestionInterval],
    packages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group overlapping intervals connected by directed route dependency."""
    if not intervals:
        return []
    by_id = {interval.id: interval for interval in intervals}
    parent = {interval.id: interval.id for interval in intervals}

    def find(item_id: str) -> str:
        while parent[item_id] != item_id:
            parent[item_id] = parent[parent[item_id]]
            item_id = parent[item_id]
        return item_id

    def union(left: str, right: str) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    resource_upstream: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for edge in scenario.edges.values():
        resource_upstream.setdefault(("edge", edge.target), set()).add(("edge", edge.id))
        node_device = scenario.device_for_node(edge.target)
        if node_device is not None:
            resource_upstream.setdefault(("device", node_device.id), set()).add(("edge", edge.id))
    for device in scenario.device_list():
        for edge in scenario.edges.values():
            if edge.target == device.node_id:
                resource_upstream.setdefault(("device", device.id), set()).add(("edge", edge.id))

    def overlaps(left: CongestionInterval, right: CongestionInterval) -> bool:
        left_end = left.end_time or scenario_present_end(scenario, packages)
        right_end = right.end_time or scenario_present_end(scenario, packages)
        return left.start_time <= right_end and right.start_time <= left_end

    for left_index, left in enumerate(intervals):
        left_key = (left.resource_type, left.resource_id)
        upstream_keys = resource_upstream.get(left_key, set())
        for right in intervals[left_index + 1 :]:
            right_key = (right.resource_type, right.resource_id)
            connected = right_key in upstream_keys or left_key in resource_upstream.get(right_key, set())
            shared_packages = bool(set(left.involved_package_ids) & set(right.involved_package_ids))
            if overlaps(left, right) and (connected or shared_packages):
                union(left.id, right.id)

    groups: dict[str, list[CongestionInterval]] = {}
    for interval in intervals:
        groups.setdefault(find(interval.id), []).append(interval)
    chains: list[dict[str, Any]] = []
    chain_seq = 0
    for group_intervals in groups.values():
        if len(group_intervals) == 1:
            interval = group_intervals[0]
            chains.append(
                {
                    "chain_id": f"CHAIN-{chain_seq + 1:02d}",
                    "kind": "single_point",
                    "interval_ids": [interval.id],
                    "resources": [_interval_resource_ref(interval)],
                    "start_time": interval.start_time,
                    "end_time": interval.end_time,
                    "propagation": "single",
                }
            )
            chain_seq += 1
            continue
        ordered = sorted(group_intervals, key=lambda item: (item.start_time, item.resource_type, item.resource_id))
        chain_seq += 1
        chain_id = f"CHAIN-{chain_seq:02d}"
        roots = [item for item in ordered if item.start_time == min(candidate.start_time for candidate in ordered)]
        chains.append(
            {
                "chain_id": chain_id,
                "kind": "upstream_chain",
                "interval_ids": [item.id for item in ordered],
                "resources": [_interval_resource_ref(item) for item in ordered],
                "start_time": min(item.start_time for item in ordered),
                "end_time": max(item.end_time or min(item.end_time or item.start_time for item in ordered) for item in ordered),
                "propagation": "upstream_diffusion",
                "root_resource_ids": sorted({item.resource_id for item in roots}),
                "package_ids": sorted(set().union(*(item.involved_package_ids for item in ordered))),
            }
        )
    chains.sort(key=lambda chain: (chain["start_time"], chain["chain_id"]))
    for index, chain in enumerate(chains, start=1):
        chain["chain_id"] = f"CHAIN-{index:02d}"
        for interval_id in chain["interval_ids"]:
            by_id[interval_id]  # retained for debugging/reference
    return chains


def scenario_present_end(scenario: Scenario, packages: list[dict[str, Any]]) -> Fraction:
    ends = [package["completion_time"] for package in packages if package.get("completion_time") is not None]
    event_ends = [event.end for event in scenario.events]
    return max(ends + event_ends + [Fraction(0)])


def _interval_resource_ref(interval: CongestionInterval) -> dict[str, Any]:
    return {
        "interval_id": interval.id,
        "resource_type": interval.resource_type,
        "resource_id": interval.resource_id,
        "node_id": interval.node_id,
        "device_id": interval.device_id,
        "start_time": interval.start_time,
        "end_time": interval.end_time,
        "duration": interval.duration,
        "peak_backlog": interval.peak_backlog,
    }


def simulate(scenario: Scenario) -> SimulationResult:
    return SimulationEngine(scenario).run()


def result_summary_text(result: SimulationResult) -> str:
    lines = [
        f"场景: {result.scenario.name}",
        f"包裹数: {len(result.packages)}",
        f"拥堵区间: {len(result.congestion_intervals)}",
        f"故障影响记录: {len(result.failure_impacts)}",
    ]
    for interval in result.congestion_intervals:
        lines.append(
            f"  {interval.id} {interval.resource_type}:{interval.resource_id} "
            f"{format_time(interval.start_time)}->{format_time(interval.end_time)} "
            f"峰值积压 {interval.peak_backlog}"
        )
    return "\n".join(lines)
