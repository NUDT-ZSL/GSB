"""Discrete-event connection-pool and backend-forwarding simulation."""

from __future__ import annotations

import hashlib
import heapq
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .model import (
    INF_TICK,
    ConfigTimeline,
    OutageWindow,
    PoolConfig,
    Project,
    RequestSpec,
    request_priority,
    ticks_to_seconds,
)


@dataclass
class _Connection:
    id: str
    created_tick: int
    last_assigned_tick: int | None = None
    idle_since_tick: int | None = None
    closed_tick: int | None = None
    active: int = 0
    assignments: int = 0
    reuse_count: int = 0
    max_active: int = 0
    assigned_request_ids: list[str] = field(default_factory=list)
    wait_queue: list[str] = field(default_factory=list)


@dataclass
class _RequestState:
    spec: RequestSpec
    batch_rank: int = 0
    status: str = "new"
    initial_instance_id: str | None = None
    current_instance_id: str | None = None
    connection_id: str | None = None
    connection_reused: bool | None = None
    connection_reuse_count: int | None = None
    active_requests_on_connection: int | None = None
    pool_queue_position: int | None = None
    connection_queue_position: int | None = None
    allocation_order: int | None = None
    pool_wait_start: int | None = None
    pool_wait_end: int | None = None
    dispatch_tick: int | None = None
    connection_wait_end: int | None = None
    start_tick: int | None = None
    finish_tick: int | None = None
    failure_tick: int | None = None
    processing_tick: int = 0
    reroute_delay_tick: int = 0
    reroutes: list[dict[str, Any]] = field(default_factory=list)
    deadline_tick: int = 0
    unreachable_reason: str | None = None

    @property
    def terminal_tick(self) -> int | None:
        if self.finish_tick is not None:
            return self.finish_tick
        return self.failure_tick


class SimulationEngine:
    """Advance one project under one (optionally time-varying) configuration."""

    def __init__(
        self,
        project: Project,
        config: ConfigTimeline | PoolConfig,
        *,
        outage_windows: tuple[OutageWindow, ...] | list[OutageWindow] | None = None,
        selection_seed: int | None = None,
        health_restore_ticks: dict[str, int] | None = None,
    ) -> None:
        self.project = project
        if isinstance(config, PoolConfig):
            self.config_timeline = ConfigTimeline(config)
        else:
            self.config_timeline = config
        self.outages = tuple(project.outages if outage_windows is None else outage_windows)
        self.health_restore_ticks = dict(health_restore_ticks or {})
        self.selection_seed = project.seed if selection_seed is None else selection_seed
        self.priorities = dict(project.request_type_priorities)
        self.instances = tuple(sorted(project.instances, key=lambda item: item.id))
        self.instance_by_id = {item.id: item for item in self.instances}

        self.states: dict[str, _RequestState] = {
            spec.id: _RequestState(spec=spec) for spec in project.requests
        }
        self.connections: dict[str, _Connection] = {}
        self._next_connection_number = 1
        self._next_event_sequence = 1
        self._next_allocation_order = 1
        self.pool_queue: list[str] = []
        self.event_heap: list[tuple[int, int, int, str, Any]] = []
        self._closed_connections: list[_Connection] = []
        self._arrivals_by_tick: dict[int, list[str]] = defaultdict(list)
        self._prepared = False

    def run(self) -> dict[str, Any]:
        self._ensure_prepared()
        self._drain_all_events()
        return self._build_output()

    def run_with_change(
        self,
        *,
        change_tick: int,
        changed_config: ConfigTimeline,
        changed_outages: tuple[OutageWindow, ...] | list[OutageWindow],
        health_restore_ticks: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """Replay only from a change boundary, reusing the live prefix state."""

        self._ensure_prepared()
        while self.event_heap and self.event_heap[0][0] < change_tick:
            self._process_next_tick()
        self.config_timeline = changed_config
        self._replace_outage_plan(tuple(changed_outages), minimum_start_tick=change_tick)
        self.health_restore_ticks.update(health_restore_ticks or {})
        self._drain_all_events()
        return self._build_output()

    def _ensure_prepared(self) -> None:
        if not self._prepared:
            self._prepare_events()
            self._prepared = True

    def _drain_all_events(self) -> None:
        while self.event_heap:
            self._process_next_tick()

    def _process_next_tick(self) -> None:
        tick = self.event_heap[0][0]
        batch: list[tuple[int, int, int, str, Any]] = []
        while self.event_heap and self.event_heap[0][0] == tick:
            batch.append(heapq.heappop(self.event_heap))

        completions = [event for event in batch if event[3] == "completion"]
        completions.sort(key=lambda item: (item[1], item[2]))
        for _, _, _, _, request_id in completions:
            self._complete(request_id, tick)

        outages = [event for event in batch if event[3] == "outage"]
        outages.sort(key=lambda item: (item[1], item[2]))
        for _, _, _, _, outage in outages:
            self._process_outage(tick, outage)

        self._expire_idle_connections(tick)
        self._pump_capacity(tick)

        arrival_events = [event for event in batch if event[3] == "arrival"]
        arrival_events.sort(key=lambda item: (item[1], item[2]))
        for _, _, _, _, request_ids in arrival_events:
            for request_id in request_ids:
                self._handle_arrival(request_id, tick)

    def _build_output(self) -> dict[str, Any]:
        results = [
            self._result_for(self.states[spec.id])
            for spec in sorted(self.project.requests, key=lambda item: item.input_index)
        ]
        timeouts = [
            result
            for result in results
            if result["timed_out"] is True
        ]
        unreachable = [
            result for result in results if result["status"] == "unreachable"
        ]
        connections = self._connection_results()
        return {
            "per_request": results,
            "timeout_requests": timeouts,
            "unreachable_requests": unreachable,
            "connections": connections,
            "totals": {
                "request_count": len(results),
                "completed_count": sum(
                    1 for result in results if result["status"] == "completed"
                ),
                "unreachable_count": len(unreachable),
                "timeout_count": len(timeouts),
                "reuse_hits": sum(
                    1 for result in results if result["connection_reused"] is True
                ),
                "new_connections_created": len(connections),
                "connection_reuse_events": sum(
                    int(item["reuse_count"]) for item in connections
                ),
            },
        }

    def _replace_outage_plan(
        self,
        outages: tuple[OutageWindow, ...],
        *,
        minimum_start_tick: int,
    ) -> None:
        self.outages = outages
        kept_events = [
            event for event in self.event_heap if event[3] != "outage"
        ]
        self.event_heap = kept_events
        heapq.heapify(self.event_heap)
        for outage in outages:
            if outage.start_tick < minimum_start_tick or outage.start_tick >= INF_TICK:
                continue
            heapq.heappush(
                self.event_heap,
                (
                    outage.start_tick,
                    1,
                    self._next_event_sequence,
                    "outage",
                    outage,
                ),
            )
            self._next_event_sequence += 1

    def _prepare_events(self) -> None:
        arrivals: dict[int, list[_RequestState]] = defaultdict(list)
        for spec in self.project.requests:
            arrivals[spec.arrival_tick].append(self.states[spec.id])

        for tick in sorted(arrivals):
            ordered = sorted(
                arrivals[tick],
                key=lambda state: (
                    -request_priority(state.spec.request_type, self.priorities),
                    state.spec.arrival_order,
                    state.spec.id,
                ),
            )
            for index, state in enumerate(ordered, start=1):
                state.batch_rank = index
            self._arrivals_by_tick[tick] = [state.spec.id for state in ordered]
            heapq.heappush(
                self.event_heap,
                (tick, 0, self._next_event_sequence, "arrival", tuple(state.spec.id for state in ordered)),
            )
            self._next_event_sequence += 1

        for outage in self.outages:
            if outage.start_tick >= INF_TICK:
                continue
            heapq.heappush(
                self.event_heap,
                (
                    outage.start_tick,
                    1,
                    self._next_event_sequence,
                    "outage",
                    outage,
                ),
            )
            self._next_event_sequence += 1

    def _handle_arrival(self, request_id: str, tick: int) -> None:
        state = self.states[request_id]
        state.deadline_tick = self.config_timeline.at(tick).verify_deadline_tick
        selected = self._select_instance(state, tick, purpose="initial", excluded=())
        state.initial_instance_id = selected
        state.current_instance_id = selected
        if selected is None:
            self._mark_unreachable(state, tick, "no_healthy_instance_at_arrival")
            return
        if self._try_acquire_and_start(state, tick):
            return
        state.status = "waiting_pool"
        state.pool_wait_start = tick
        self.pool_queue.append(request_id)
        state.pool_queue_position = len(self.pool_queue)

    def _try_acquire_and_start(self, state: _RequestState, tick: int) -> bool:
        cfg = self.config_timeline.at(tick)
        candidates = [
            connection
            for connection in self.connections.values()
            if connection.active < cfg.max_concurrent_per_connection
        ]
        if candidates:
            connection = min(
                candidates,
                key=lambda item: (
                    item.active,
                    item.last_assigned_tick if item.last_assigned_tick is not None else -1,
                    item.id,
                ),
            )
            self._start_on_connection(state, connection, tick)
            return True
        if len(self.connections) < cfg.max_idle_connections:
            connection = self._create_connection(tick)
            self._start_on_connection(state, connection, tick)
            return True
        return False

    def _start_on_connection(
        self,
        state: _RequestState,
        connection: _Connection,
        tick: int,
    ) -> None:
        if not self._ensure_instance_startable(state, tick):
            return
        cfg = self.config_timeline.at(tick)
        was_reuse = connection.assignments > 0
        connection.assignments += 1
        if was_reuse:
            connection.reuse_count += 1
        connection.active += 1
        connection.max_active = max(connection.max_active, connection.active)
        connection.last_assigned_tick = tick
        connection.idle_since_tick = None
        connection.assigned_request_ids.append(state.spec.id)

        state.connection_id = connection.id
        state.connection_reused = was_reuse
        state.connection_reuse_count = connection.reuse_count
        state.active_requests_on_connection = connection.active
        state.start_tick = tick
        state.connection_wait_end = tick
        state.allocation_order = self._next_allocation_order
        self._next_allocation_order += 1
        state.status = "started"
        state.processing_tick = state.spec.delay_samples[state.current_instance_id or ""]
        finish_tick = tick + state.processing_tick + state.reroute_delay_tick
        heapq.heappush(
            self.event_heap,
            (
                finish_tick,
                0,
                self._next_event_sequence,
                "completion",
                state.spec.id,
            ),
        )
        self._next_event_sequence += 1

    def _ensure_instance_startable(self, state: _RequestState, tick: int) -> bool:
        instance_id = state.current_instance_id
        if instance_id is not None and self._is_healthy(instance_id, tick):
            return True
        self._reroute(state, tick, reason="instance_unhealthy_at_start")
        return state.status != "unreachable"

    def _complete(self, request_id: str, tick: int) -> None:
        state = self.states[request_id]
        if state.status != "started":
            return
        state.status = "completed"
        state.finish_tick = tick
        connection = self.connections.get(state.connection_id or "")
        if connection is not None:
            connection.active = max(0, connection.active - 1)
            if connection.active == 0:
                connection.idle_since_tick = tick

    def _pump_capacity(self, tick: int) -> None:
        cfg = self.config_timeline.at(tick)

        for connection in sorted(self.connections.values(), key=lambda item: item.id):
            while (
                connection.active < cfg.max_concurrent_per_connection
                and connection.wait_queue
            ):
                request_id = connection.wait_queue.pop(0)
                state = self.states[request_id]
                if state.status != "waiting_connection":
                    continue
                self._start_on_connection(state, connection, tick)

        if not self.pool_queue or not self._capacity_available(cfg):
            return

        waiters = list(self.pool_queue)
        self.pool_queue.clear()
        for request_id in waiters:
            state = self.states[request_id]
            if state.status != "waiting_pool":
                continue
            state.pool_wait_end = tick
            state.dispatch_tick = tick
            if self._try_acquire_and_start(state, tick):
                continue
            target = self._least_loaded_connection()
            if target is None:
                state.status = "waiting_pool"
                state.pool_wait_end = None
                state.dispatch_tick = None
                self.pool_queue.append(request_id)
                continue
            state.status = "waiting_connection"
            state.connection_id = target.id
            target.wait_queue.append(request_id)
            state.connection_queue_position = len(target.wait_queue)

    def _capacity_available(self, cfg: PoolConfig) -> bool:
        if len(self.connections) < cfg.max_idle_connections:
            return True
        return any(
            connection.active < cfg.max_concurrent_per_connection
            for connection in self.connections.values()
        )

    def _least_loaded_connection(self) -> _Connection | None:
        if not self.connections:
            return None
        return min(
            self.connections.values(),
            key=lambda item: (item.active, len(item.wait_queue), item.id),
        )

    def _create_connection(self, tick: int) -> _Connection:
        connection_id = f"conn-{self._next_connection_number:04d}"
        self._next_connection_number += 1
        connection = _Connection(id=connection_id, created_tick=tick)
        self.connections[connection_id] = connection
        return connection

    def _expire_idle_connections(self, tick: int) -> None:
        cfg = self.config_timeline.at(tick)
        to_close: list[_Connection] = []
        for connection in sorted(self.connections.values(), key=lambda item: item.id):
            if (
                connection.active == 0
                and not connection.wait_queue
                and connection.idle_since_tick is not None
                and tick - connection.idle_since_tick >= cfg.idle_timeout_tick
            ):
                to_close.append(connection)

        if len(self.connections) - len(to_close) > cfg.max_idle_connections:
            candidates = [
                connection
                for connection in self.connections.values()
                if connection.active == 0
                and not connection.wait_queue
                and connection not in to_close
            ]
            candidates.sort(
                key=lambda item: (
                    item.idle_since_tick if item.idle_since_tick is not None else -1,
                    item.id,
                )
            )
            while (
                len(self.connections) - len(to_close) > cfg.max_idle_connections
                and candidates
            ):
                to_close.append(candidates.pop(0))

        for connection in to_close:
            self._close_connection(connection, tick)

    def _close_connection(self, connection: _Connection, tick: int) -> None:
        if connection.id in self.connections:
            connection.closed_tick = tick
            del self.connections[connection.id]
            self._closed_connections.append(connection)

    def _process_outage(self, tick: int, outage: OutageWindow) -> None:
        affected = sorted(
            (
                state
                for state in self.states.values()
                if state.status in ("waiting_pool", "waiting_connection")
                and state.current_instance_id == outage.instance_id
            ),
            key=lambda state: (
                state.spec.arrival_tick,
                state.spec.arrival_order,
                state.spec.id,
            ),
        )
        for state in affected:
            self._reroute(
                state,
                tick,
                reason="transient_outage",
                event_reason=outage.reason,
                abandoned_instance_id=outage.instance_id,
            )

    def _reroute(
        self,
        state: _RequestState,
        tick: int,
        *,
        reason: str,
        event_reason: str | None = None,
        abandoned_instance_id: str | None = None,
    ) -> None:
        abandoned = abandoned_instance_id or state.current_instance_id
        if abandoned is None:
            self._mark_unreachable(state, tick, "no_instance_assigned")
            return
        target = self._select_instance(
            state,
            tick,
            purpose="reroute",
            excluded=(abandoned,),
        )
        if target is None:
            state.reroutes.append(
                {
                    "abandoned_instance_id": abandoned,
                    "target_instance_id": None,
                    "reason": "no_healthy_instance_after_outage",
                    "event_reason": event_reason or reason,
                    "at_tick": tick,
                    "extra_delay_tick": 0,
                }
            )
            self._mark_unreachable(
                state,
                tick,
                "no_healthy_instance_after_outage",
            )
            return
        penalty = self.config_timeline.at(tick).reroute_penalty_tick
        state.reroutes.append(
            {
                "abandoned_instance_id": abandoned,
                "target_instance_id": target,
                "reason": reason,
                "event_reason": event_reason or reason,
                "at_tick": tick,
                "extra_delay_tick": penalty,
            }
        )
        state.current_instance_id = target
        state.reroute_delay_tick += penalty

    def _mark_unreachable(
        self,
        state: _RequestState,
        tick: int,
        reason: str,
    ) -> None:
        state.status = "unreachable"
        state.failure_tick = tick
        state.unreachable_reason = reason
        if state.pool_wait_start is not None and state.pool_wait_end is None:
            state.pool_wait_end = tick
        if state.dispatch_tick is not None:
            state.connection_wait_end = tick
        if state.spec.id in self.pool_queue:
            self.pool_queue.remove(state.spec.id)
        if state.connection_id:
            connection = self.connections.get(state.connection_id)
            if connection is not None and state.spec.id in connection.wait_queue:
                connection.wait_queue.remove(state.spec.id)

    def _select_instance(
        self,
        state: _RequestState,
        tick: int,
        *,
        purpose: str,
        excluded: tuple[str, ...],
    ) -> str | None:
        candidates = [
            instance
            for instance in self.instances
            if instance.weight > 0
            and instance.id not in excluded
            and self._is_healthy(instance.id, tick)
        ]
        if not candidates:
            return None
        total_weight = sum(instance.weight for instance in candidates)
        excluded_key = ",".join(sorted(excluded))
        key = (
            f"{self.selection_seed}|{self.project.seed}|{state.spec.id}|"
            f"{purpose}|{tick}|{excluded_key}|{len(state.reroutes)}"
        )
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        draw = int.from_bytes(digest[:16], "big") % total_weight
        cumulative = 0
        for instance in candidates:
            cumulative += instance.weight
            if draw < cumulative:
                return instance.id
        return candidates[-1].id

    def _is_healthy(self, instance_id: str, tick: int) -> bool:
        instance = self.instance_by_id.get(instance_id)
        if instance is None:
            return False
        restored = (
            instance_id in self.health_restore_ticks
            and tick >= self.health_restore_ticks[instance_id]
        )
        if not instance.healthy and not restored:
            return False
        return not any(
            outage.instance_id == instance_id
            and outage.start_tick <= tick < outage.end_tick
            for outage in self.outages
        )

    def _result_for(self, state: _RequestState) -> dict[str, Any]:
        arrival_tick = state.spec.arrival_tick
        if state.pool_wait_start is not None:
            pool_wait_end = state.pool_wait_end
            if pool_wait_end is None:
                pool_wait_end = state.terminal_tick
            pool_wait_tick = max(0, (pool_wait_end or arrival_tick) - state.pool_wait_start)
        else:
            pool_wait_tick = 0

        if state.dispatch_tick is not None:
            conn_wait_end = state.connection_wait_end
            if conn_wait_end is None:
                conn_wait_end = state.terminal_tick
            connection_wait_tick = max(
                0,
                (conn_wait_end or state.dispatch_tick) - state.dispatch_tick,
            )
        else:
            connection_wait_tick = 0

        total_wait_tick = pool_wait_tick + connection_wait_tick
        if state.start_tick is not None:
            start_tick = state.start_tick
        else:
            start_tick = arrival_tick + total_wait_tick
        settled_tick = state.finish_tick
        if settled_tick is None:
            settled_tick = state.failure_tick
        if settled_tick is not None:
            total_latency_tick = max(0, settled_tick - arrival_tick)
        elif state.status == "started":
            total_latency_tick = (
                start_tick - arrival_tick + state.processing_tick + state.reroute_delay_tick
            )
        else:
            total_latency_tick = total_wait_tick

        completed = state.status == "completed"
        unreachable = state.status == "unreachable"
        applied_processing_tick = state.processing_tick if completed else 0
        applied_reroute_tick = state.reroute_delay_tick if completed else 0
        is_scan = state.spec.request_type == "scan"
        if is_scan and unreachable:
            timed_out = True
            deadline_met = False
        elif is_scan and completed:
            timed_out = total_latency_tick > state.deadline_tick
            deadline_met = not timed_out
        else:
            timed_out = False
            deadline_met = None

        breakdown = {
            "pool_wait": ticks_to_seconds(pool_wait_tick),
            "connection_wait": ticks_to_seconds(connection_wait_tick),
            "instance_processing": ticks_to_seconds(applied_processing_tick),
            "outage_reroute": ticks_to_seconds(applied_reroute_tick),
        }
        dominant = self._dominant_component(
            pool_wait_tick=pool_wait_tick,
            connection_wait_tick=connection_wait_tick,
            processing_tick=applied_processing_tick,
            reroute_tick=applied_reroute_tick,
        )
        if unreachable:
            timeout_attribution = "instance_unreachable"
        elif timed_out:
            timeout_attribution = dominant
        else:
            timeout_attribution = None

        reroutes = [
            {
                "abandoned_instance_id": item["abandoned_instance_id"],
                "target_instance_id": item["target_instance_id"],
                "reason": item["reason"],
                "event_reason": item["event_reason"],
                "at_seconds": ticks_to_seconds(item["at_tick"]),
                "extra_delay_seconds": ticks_to_seconds(item["extra_delay_tick"]),
            }
            for item in state.reroutes
        ]
        completed_reroutes = [
            item for item in state.reroutes if item["target_instance_id"] is not None
        ]

        return {
            "request_id": state.spec.id,
            "input_index": state.spec.input_index,
            "arrival_time": ticks_to_seconds(arrival_tick),
            "arrival_order": state.spec.arrival_order,
            "entrance_id": state.spec.entrance_id,
            "gate_id": state.spec.gate_id,
            "request_type": state.spec.request_type,
            "status": state.status,
            "status_reason": state.unreachable_reason,
            "connection_id": state.connection_id,
            "connection_reused": state.connection_reused,
            "new_connection": (
                None
                if state.connection_reused is None
                else not state.connection_reused
            ),
            "connection_reuse_count": state.connection_reuse_count,
            "active_requests_on_connection": state.active_requests_on_connection,
            "queue_position": state.batch_rank,
            "queue_position_kind": "arrival_batch_priority",
            "arrival_batch_rank": state.batch_rank,
            "pool_queue_position": state.pool_queue_position,
            "connection_queue_position": state.connection_queue_position,
            "allocation_order": state.allocation_order,
            "pool_wait_seconds": ticks_to_seconds(pool_wait_tick),
            "connection_wait_seconds": ticks_to_seconds(connection_wait_tick),
            "total_wait_seconds": ticks_to_seconds(total_wait_tick),
            "initial_instance_id": state.initial_instance_id,
            "instance_id": state.current_instance_id,
            "reroutes": reroutes,
            "reroute_count": len(completed_reroutes),
            "reroute_delay_seconds": ticks_to_seconds(applied_reroute_tick),
            "processing_delay_seconds": ticks_to_seconds(applied_processing_tick),
            "start_time_seconds": ticks_to_seconds(start_tick if state.start_tick is not None else None),
            "finish_time_seconds": ticks_to_seconds(state.finish_tick),
            "settled_time_seconds": ticks_to_seconds(settled_tick),
            "total_latency_seconds": ticks_to_seconds(total_latency_tick),
            "deadline_seconds": ticks_to_seconds(state.deadline_tick),
            "timed_out": timed_out,
            "deadline_met": deadline_met,
            "dominant_delay_component": dominant,
            "timeout_attribution": timeout_attribution,
            "unreachable": unreachable,
            "unreachable_reason": state.unreachable_reason,
            "delay_breakdown_seconds": breakdown,
        }

    @staticmethod
    def _dominant_component(
        *,
        pool_wait_tick: int,
        connection_wait_tick: int,
        processing_tick: int,
        reroute_tick: int,
    ) -> str | None:
        # Fixed tie-break order keeps attribution unique.
        candidates = [
            ("outage_reroute", reroute_tick),
            ("instance_processing", processing_tick),
            ("connection_pool_full", pool_wait_tick),
            ("connection_concurrency", connection_wait_tick),
        ]
        best: tuple[int, int, str] | None = None
        for order, (name, value) in enumerate(candidates):
            if value <= 0:
                continue
            score = (int(value), -order, name)
            if best is None or score > best:
                best = score
        return best[2] if best is not None else None

    def _connection_results(self) -> list[dict[str, Any]]:
        all_connections = list(self.connections.values()) + list(self._closed_connections)
        all_connections.sort(key=lambda item: item.id)
        return [
            {
                "connection_id": item.id,
                "created_time_seconds": ticks_to_seconds(item.created_tick),
                "closed_time_seconds": ticks_to_seconds(item.closed_tick),
                "last_assigned_time_seconds": ticks_to_seconds(item.last_assigned_tick),
                "assignments": item.assignments,
                "reuse_count": item.reuse_count,
                "max_active_requests": item.max_active,
                "assigned_request_ids": list(item.assigned_request_ids),
            }
            for item in all_connections
        ]


def make_health_plan(
    project: Project,
    *,
    change_tick: int | None,
    health_overrides: dict[str, str] | None,
) -> list[OutageWindow]:
    """Apply down/up health changes to the baseline outage windows.

    ``down`` creates an outage from the change instant to the end of time.
    ``up`` clips baseline outages at the change instant and suppresses later
    outage starts for that instance.
    """

    overrides = health_overrides or {}
    if not overrides or change_tick is None:
        return list(project.outages)

    windows: list[OutageWindow] = []
    up_instances = {
        instance_id
        for instance_id, status in overrides.items()
        if status == "up"
    }
    for outage in project.outages:
        if outage.instance_id in up_instances:
            if outage.start_tick < change_tick < outage.end_tick:
                windows.append(
                    OutageWindow(
                        id=f"{outage.id}-clipped",
                        instance_id=outage.instance_id,
                        start_tick=outage.start_tick,
                        end_tick=change_tick,
                        reason=outage.reason,
                    )
                )
            elif outage.start_tick < change_tick:
                windows.append(outage)
            continue
        windows.append(outage)

    for instance_id, status in sorted(overrides.items()):
        if status == "down":
            windows.append(
                OutageWindow(
                    id=f"override-down-{instance_id}",
                    instance_id=instance_id,
                    start_tick=change_tick,
                    end_tick=INF_TICK,
                    reason="health_override_down",
                )
            )
    windows.sort(key=lambda item: (item.start_tick, item.instance_id, item.id))
    return windows

