from __future__ import annotations

import itertools
import math
from collections import defaultdict
from typing import Any, Iterable

from .config import LabConfig
from .models import (
    DeviceSpec,
    EventRecord,
    KernelResult,
    Lease,
    ReplicaRuntime,
    ReplicaSpec,
)


class LeaseKernel:
    """Deterministic event-driven lease state machine.

    Capacity semantics: a lease reserves ``estimated_slices`` units of the
    device's time-slice budget for its whole logical interval.  At any tick the
    sum of the reserved slices of overlapping leases may not exceed
    ``time_slice_capacity``.  Likewise, resident memory of overlapping leases
    may not exceed ``memory_capacity_mb``.
    """

    def __init__(
        self,
        config: LabConfig,
        replicas: list[ReplicaSpec],
        devices: list[DeviceSpec],
        event_stream: dict[str, Any],
    ):
        if not devices:
            raise ValueError("at least one device is required")
        self.config = config
        self.replica_specs = replicas
        self.devices = devices
        self.device_by_id = {device.device_id: device for device in devices}
        self.default_device_id = str(
            event_stream.get("device_id") or devices[0].device_id
        )
        if self.default_device_id not in self.device_by_id:
            raise ValueError(f"unknown device {self.default_device_id}")
        self.event_stream = event_stream
        last_input_tick = max(
            (
                int(event.get("tick", event.get("logical_tick", 0)))
                for event in event_stream.get("events", [])
            ),
            default=0,
        )
        longest_batch = max(
            (replica.estimated_slices for replica in replicas),
            default=0,
        )
        self.end_tick = max(
            int(config.simulation_end_tick),
            last_input_tick + longest_batch,
        )

        self.runtimes: dict[str, ReplicaRuntime] = {
            spec.replica_id: ReplicaRuntime(spec=spec) for spec in replicas
        }
        self.active: dict[str, Lease] = {}
        self.queue: list[str] = []
        self.events: list[EventRecord] = []
        self.leases: list[Lease] = []
        self._event_seq = 0
        self._lease_seq = 0
        self._input_event_by_tick: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for raw in event_stream.get("events", []):
            tick = int(raw.get("tick", raw.get("logical_tick", 0)))
            self._input_event_by_tick[tick].append(raw)
        self._edge_reported: set[tuple[int, str, int]] = set()
        self._initial_states = self._build_initial_states()

    def _build_initial_states(self) -> list[dict[str, Any]]:
        return [
            {
                "replica_id": rt.spec.replica_id,
                "scanner_group": rt.spec.scanner_group,
                "memory_required_mb": rt.spec.memory_required_mb,
                "estimated_slices": rt.spec.estimated_slices,
                "retention_weight": rt.spec.retention_weight,
                "lease_state": "IDLE",
                "lease_id": None,
                "request_tick": None,
                "queued_since_tick": None,
                "queue_position": None,
                "granted_tick": None,
                "occupied_interval": None,
                "expected_expiry_tick": None,
            }
            for rt in self.runtimes.values()
        ]

    # ------------------------------------------------------------------
    # Event and queue bookkeeping
    def _emit(
        self,
        tick: int,
        event_type: str,
        replica_id: str | None,
        reason: str,
        payload: dict[str, Any] | None = None,
        *,
        device_id: str | None = None,
        event_id: str | None = None,
    ) -> EventRecord:
        self._event_seq += 1
        record = EventRecord(
            seq=self._event_seq,
            event_id=event_id or f"ledger-{self._event_seq:06d}",
            tick=tick,
            event_type=event_type,
            device_id=device_id or self.default_device_id,
            replica_id=replica_id,
            reason=reason,
            payload=dict(payload or {}),
        )
        self.events.append(record)
        return record

    def _priority_score(self, replica_id: str, tick: int) -> float:
        rt = self.runtimes[replica_id]
        waited = rt.waited_ticks_at(tick)
        return (
            self.config.priority_retention_factor * rt.spec.retention_weight
            + self.config.priority_wait_factor * waited
        )

    def _queue_key(self, replica_id: str, tick: int) -> tuple[float, float, str]:
        rt = self.runtimes[replica_id]
        return (
            -self._priority_score(replica_id, tick),
            -rt.spec.retention_weight,
            replica_id,
        )

    def _admission_key(self, replica_id: str) -> tuple[float, str]:
        # Requirement: simultaneous grants are stably ordered by descending
        # retention weight and then ascending replica id.
        return (-self.runtimes[replica_id].spec.retention_weight, replica_id)

    def _eviction_score(self, replica_id: str, tick: int) -> float:
        rt = self.runtimes[replica_id]
        return (
            self.config.eviction_retention_factor * rt.spec.retention_weight
            + self.config.eviction_wait_factor * rt.waited_ticks_at(tick)
        )

    def _sort_queue(self, tick: int) -> None:
        self.queue.sort(key=lambda rid: self._queue_key(rid, tick))

    def _insert_queue(self, replica_id: str, tick: int) -> int:
        self.queue.append(replica_id)
        self._sort_queue(tick)
        return self.queue.index(replica_id) + 1

    def _queue_replay_order(self, before: Iterable[str], added: str, tick: int) -> list[str]:
        candidate = list(before)
        candidate.append(added)
        return sorted(candidate, key=lambda rid: self._queue_key(rid, tick))

    # ------------------------------------------------------------------
    # Capacity and projection helpers
    def _active_slices(self) -> int:
        return sum(lease.time_slices for lease in self.active.values())

    def _active_memory(self) -> int:
        return sum(lease.memory_mb for lease in self.active.values())

    def _free_slices(self) -> int:
        return self.device_by_id[self.default_device_id].time_slice_capacity - (
            self._active_slices()
        )

    def _free_memory(self) -> int:
        return self.device_by_id[self.default_device_id].memory_capacity_mb - (
            self._active_memory()
        )

    def _can_admit(self, replica_id: str) -> bool:
        spec = self.runtimes[replica_id].spec
        return (
            spec.estimated_slices <= self._free_slices()
            and spec.memory_required_mb <= self._free_memory()
        )

    def _interval_capacity_ok(
        self,
        replica_id: str,
        start_tick: int,
        end_tick: int,
        exclude_lease_id: str | None = None,
    ) -> bool:
        spec = self.runtimes[replica_id].spec
        device = self.device_by_id[self.default_device_id]
        for tick in range(start_tick, end_tick):
            slices = spec.estimated_slices
            memory = spec.memory_required_mb
            for lease in self.active.values():
                if lease.lease_id == exclude_lease_id:
                    continue
                if lease.start_tick <= tick < lease.end_tick:
                    slices += lease.time_slices
                    memory += lease.memory_mb
            if slices > device.time_slice_capacity:
                return False
            if memory > device.memory_capacity_mb:
                return False
        return True

    def _estimate_next_lease_tick(
        self,
        replica_id: str,
        start_tick: int,
    ) -> int | None:
        """Project future grants from known leases, ignoring future arrivals.

        The estimate is deliberately deterministic and conservative.  Overdue
        leases are assumed not to release by themselves because their completion
        event has already been missed.
        """

        projection_active: list[dict[str, Any]] = []
        for lease in self.active.values():
            end = math.inf if lease.status == "overdue" else lease.end_tick
            projection_active.append(
                {
                    "slices": lease.time_slices,
                    "memory": lease.memory_mb,
                    "end": end,
                }
            )
        projection_queue = list(self.queue)
        device = self.device_by_id[self.default_device_id]
        target_rt = self.runtimes[replica_id]
        for tick in range(start_tick, self.end_tick + 2):
            still_active = []
            for item in projection_active:
                if float(item["end"]) <= tick:
                    continue
                still_active.append(item)
            projection_active = still_active
            projection_queue.sort(key=lambda rid: self._queue_key(rid, tick))
            while projection_queue:
                head = projection_queue[0]
                head_rt = self.runtimes[head]
                if tick < head_rt.cooldown_until_tick:
                    break
                used_slices = sum(item["slices"] for item in projection_active)
                used_memory = sum(item["memory"] for item in projection_active)
                if (
                    head_rt.spec.estimated_slices
                    > device.time_slice_capacity - used_slices
                    or head_rt.spec.memory_required_mb
                    > device.memory_capacity_mb - used_memory
                ):
                    break
                if head == replica_id:
                    return tick
                projection_queue.pop(0)
                projection_active.append(
                    {
                        "slices": head_rt.spec.estimated_slices,
                        "memory": head_rt.spec.memory_required_mb,
                        "end": tick + head_rt.spec.estimated_slices,
                    }
                )
        return None

    # ------------------------------------------------------------------
    # Main loop
    def run(self) -> KernelResult:
        for tick in range(0, self.end_tick + 1):
            self._process_tick(tick)
        self._finalize_open_leases()
        utilization = self._build_utilization()
        capacity_audit = self.audit_capacity()
        summary = self._build_summary(capacity_audit)
        return KernelResult(
            version=self.config.ledger_version,
            device_id=self.default_device_id,
            simulation_end_tick=self.end_tick,
            initial_states=self._initial_states,
            events=self.events,
            leases=self.leases,
            utilization=utilization,
            capacity_audit=capacity_audit,
            summary=summary,
        )

    def _process_tick(self, tick: int) -> None:
        self._sort_queue(tick)
        raw_events = self._input_event_by_tick.get(tick, [])
        priorities = {"complete": 0, "renew": 1, "request": 2}
        raw_events = sorted(
            raw_events,
            key=lambda event: (
                priorities.get(
                    str(event.get("type", event.get("event_type"))), 9
                ),
                str(event.get("event_id", "")),
            ),
        )
        for raw in raw_events:
            event_type = str(raw.get("type", raw.get("event_type")))
            replica_id = str(raw.get("replica_id"))
            if event_type == "complete":
                self._handle_complete(tick, replica_id, raw)
            elif event_type == "renew":
                self._handle_renew(tick, replica_id, raw)

        for raw in raw_events:
            event_type = str(raw.get("type", raw.get("event_type")))
            if event_type == "request":
                self._handle_request(
                    tick, str(raw.get("replica_id")), raw
                )

        newly_expired: list[str] = []
        for lease in list(self.active.values()):
            if lease.status == "active" and tick >= lease.end_tick:
                lease.status = "overdue"
                lease.expired_at_tick = tick
                rt = self.runtimes[lease.replica_id]
                rt.state = "overdue"
                newly_expired.append(lease.replica_id)
                self._emit(
                    tick,
                    "LEASE_EXPIRED",
                    lease.replica_id,
                    "lease_expired_without_completion",
                    {
                        "lease_id": lease.lease_id,
                        "start_tick": lease.start_tick,
                        "expected_end_tick": lease.end_tick,
                        "interval": [lease.start_tick, lease.end_tick],
                        "renewal_count": lease.renewal_count,
                    },
                )

        self._handle_evictions(tick, newly_expired)
        self._admit_until_blocked(tick)

    def _handle_request(
        self, tick: int, replica_id: str, raw: dict[str, Any]
    ) -> None:
        rt = self.runtimes[replica_id]
        if rt.state in {"waiting", "leased", "overdue"}:
            self._emit(
                tick,
                "REQUEST_IGNORED",
                replica_id,
                "replica_already_has_active_or_queued_request",
                {
                    "event_id": raw.get("event_id"),
                    "current_state": rt.state,
                },
            )
            return
        rt.state = "waiting"
        rt.request_tick = tick
        rt.queued_since_tick = tick
        rt.request_count += 1
        rt.lease_id = None
        rt.cooldown_until_tick = 0
        position = self._insert_queue(replica_id, tick)
        batch_id = raw.get("batch_id")
        self._emit(
            tick,
            "REQUEST_ENQUEUED",
            replica_id,
            "request_arrived_and_enqueued",
            {
                "event_id": raw.get("event_id"),
                "batch_id": batch_id,
                "queue_position": position,
                "priority_score": self._priority_score(replica_id, tick),
            },
        )

    def _handle_renew(
        self, tick: int, replica_id: str, raw: dict[str, Any]
    ) -> None:
        rt = self.runtimes[replica_id]
        lease = self.active.get(replica_id)
        if lease is None:
            self._emit(
                tick,
                "RENEWAL_REJECTED",
                replica_id,
                "no_active_lease",
                {"event_id": raw.get("event_id")},
            )
            return
        if lease.status != "active":
            self._emit(
                tick,
                "RENEWAL_REJECTED",
                replica_id,
                "lease_already_overdue",
                {"event_id": raw.get("event_id"), "lease_id": lease.lease_id},
            )
            return
        extra_slices = int(raw.get("extra_slices", 1))
        old_end = lease.end_tick
        new_end = old_end + extra_slices
        if not self._interval_capacity_ok(
            replica_id, old_end, new_end, exclude_lease_id=lease.lease_id
        ):
            self._emit(
                tick,
                "RENEWAL_REJECTED",
                replica_id,
                "renewed_interval_would_exceed_capacity",
                {
                    "event_id": raw.get("event_id"),
                    "lease_id": lease.lease_id,
                    "old_end_tick": old_end,
                    "requested_end_tick": new_end,
                },
            )
            return
        lease.end_tick = new_end
        lease.renewal_count += 1
        rt.state = "leased"
        self._emit(
            tick,
            "LEASE_RENEWED",
            replica_id,
            "explicit_renewal_before_expiry",
            {
                "event_id": raw.get("event_id"),
                "lease_id": lease.lease_id,
                "old_expected_end_tick": old_end,
                "new_expected_end_tick": new_end,
                "extra_slices": extra_slices,
                "interval": [lease.start_tick, new_end],
                "renewal_count": lease.renewal_count,
            },
        )

    def _handle_complete(
        self, tick: int, replica_id: str, raw: dict[str, Any]
    ) -> None:
        rt = self.runtimes[replica_id]
        lease = self.active.get(replica_id)
        if lease is None:
            self._emit(
                tick,
                "COMPLETION_IGNORED",
                replica_id,
                "no_active_lease_for_completion",
                {
                    "event_id": raw.get("event_id"),
                    "batch_id": raw.get("batch_id"),
                },
            )
            return
        lease.actual_end_tick = tick
        lease.status = "completed"
        self.active.pop(replica_id, None)
        rt.lease_id = None
        rt.state = "completed"
        rt.queued_since_tick = None
        rt.completion_count += 1
        rt.last_completion_tick = tick
        self._emit(
            tick,
            "LEASE_COMPLETED",
            replica_id,
            "completion_reported_and_lease_released",
            {
                "event_id": raw.get("event_id"),
                "lease_id": lease.lease_id,
                "batch_id": raw.get("batch_id"),
                "start_tick": lease.start_tick,
                "expected_end_tick": lease.end_tick,
                "actual_end_tick": tick,
                "occupied_interval": [lease.start_tick, tick],
                "renewal_count": lease.renewal_count,
            },
        )

    def _handle_evictions(
        self, tick: int, newly_expired: list[str]
    ) -> None:
        overdue_ids = [
            replica_id
            for replica_id, lease in self.active.items()
            if lease.status == "overdue"
        ]
        if not overdue_ids:
            return

        next_waiter = self.queue[0] if self.queue else None
        minimum_evictions = 1 if newly_expired else 0
        target_spec = (
            self.runtimes[next_waiter].spec if next_waiter is not None else None
        )
        candidate_ids = sorted(
            overdue_ids,
            key=lambda rid: (
                self._eviction_score(rid, tick),
                self.runtimes[rid].spec.retention_weight,
                rid,
            ),
        )

        def target_satisfied(removed_slices: int, removed_memory: int) -> bool:
            if target_spec is None:
                return True
            return (
                target_spec.estimated_slices
                <= self._free_slices() + removed_slices
                and target_spec.memory_required_mb
                <= self._free_memory() + removed_memory
            )

        selected: list[str] = []
        removed_slices = 0
        removed_memory = 0
        for candidate in candidate_ids:
            if len(selected) >= minimum_evictions and target_satisfied(
                removed_slices, removed_memory
            ):
                break
            selected.append(candidate)
            lease = self.active[candidate]
            removed_slices += lease.time_slices
            removed_memory += lease.memory_mb
            if target_satisfied(removed_slices, removed_memory):
                break

        if not selected:
            return

        needed_slices = 0
        needed_memory = 0
        if target_spec is not None:
            needed_slices = max(
                0, target_spec.estimated_slices - self._free_slices()
            )
            needed_memory = max(
                0, target_spec.memory_required_mb - self._free_memory()
            )
        candidate_details = [
            {
                "replica_id": rid,
                "eviction_score": self._eviction_score(rid, tick),
                "retention_weight": self.runtimes[rid].spec.retention_weight,
                "waited_ticks": self.runtimes[rid].waited_ticks_at(tick),
                "time_slices": self.active[rid].time_slices,
                "memory_mb": self.active[rid].memory_mb,
            }
            for rid in candidate_ids
        ]
        self._emit(
            tick,
            "EVICTION_DECISION",
            selected[0] if selected else next_waiter,
            "lowest_eviction_score_candidates_selected_until_next_waiter_fits",
            {
                "next_waiter": next_waiter,
                "next_waiter_needed_slices": needed_slices,
                "next_waiter_needed_memory_mb": needed_memory,
                "selected_replicas": selected,
                "evicted_count": len(selected),
                "candidates": candidate_details,
                "score_formula": (
                    f"score={self.config.eviction_retention_factor}"
                    "*retention_weight+"
                    f"{self.config.eviction_wait_factor}*waited_ticks"
                ),
            },
        )

        for replica_id in selected:
            self._evict_lease(tick, replica_id)

    def _evict_lease(self, tick: int, replica_id: str) -> None:
        lease = self.active.pop(replica_id)
        rt = self.runtimes[replica_id]
        rt.lease_id = None
        rt.state = "waiting"
        rt.eviction_count += 1
        rt.last_eviction_tick = tick
        rt.regrant_after_evicted_lease_id = lease.lease_id
        rt.queued_since_tick = tick
        rt.cooldown_until_tick = tick + self.config.eviction_cooldown_ticks
        lease.status = "evicted"
        lease.actual_end_tick = tick
        self._emit(
            tick,
            "LEASE_EVICTED",
            replica_id,
            "overdue_lease_evicted_to_free_time_slices_for_waiter",
            {
                "lease_id": lease.lease_id,
                "eviction_score": self._eviction_score(replica_id, tick),
                "retention_weight": rt.spec.retention_weight,
                "waited_ticks": rt.waited_ticks_at(tick),
                "original_interval": [lease.start_tick, lease.end_tick],
                "freed_interval": [lease.start_tick, lease.end_tick],
                "freed_from_tick": tick,
                "freed_until_tick": lease.end_tick,
                "freed_time_slices": lease.time_slices,
                "freed_memory_mb": lease.memory_mb,
            },
        )
        before_queue = list(self.queue)
        position = self._insert_queue(replica_id, tick)
        replay_order = self._queue_replay_order(before_queue, replica_id, tick)
        replay_ok = replay_order == self.queue
        active_ids = set(self.active)
        queued_ids = set(self.queue)
        no_duplicate = (
            not (active_ids & queued_ids)
            and len(self.queue) == len(queued_ids)
            and all(
                self.runtimes[rid].state != "overdue"
                for rid in queued_ids
            )
        )
        no_loss = all(
            (
                rid in active_ids
                or rid in queued_ids
                or self.runtimes[rid].state in {"idle", "completed", "waiting"}
            )
            and not (
                self.runtimes[rid].state == "waiting"
                and rid not in queued_ids
            )
            for rid in self.runtimes
        )
        estimated = self._estimate_next_lease_tick(replica_id, tick)
        self._emit(
            tick,
            "REQUEUE_INSERTED",
            replica_id,
            "evicted_replica_reinserted_with_weight_and_waiting_priority",
            {
                "queue_position": position,
                "queue_length": len(self.queue),
                "priority_score": self._priority_score(replica_id, tick),
                "waited_ticks": rt.waited_ticks_at(tick),
                "estimated_next_lease_tick": estimated,
                "estimated_next_lease_basis": (
                    "projection of current queue and planned lease ends; "
                    "future arrivals/completions excluded"
                ),
                "replay_order_match": replay_ok,
                "replay_order": replay_order,
                "no_duplicate_lease": no_duplicate,
                "no_replica_loss": no_loss,
                "cooldown_until_tick": rt.cooldown_until_tick,
            },
        )

    def _admit_until_blocked(self, tick: int) -> None:
        while self.queue:
            self._sort_queue(tick)
            head = self.queue[0]
            rt = self.runtimes[head]
            if tick < rt.cooldown_until_tick:
                return
            free_slices = self._free_slices()
            free_memory = self._free_memory()
            shortfall = rt.spec.estimated_slices - free_slices
            if shortfall > 0:
                if (
                    shortfall == 1
                    and self.config.residual_fill_enabled
                    and self.config.residual_fill_short_by_one_only
                ):
                    handled = self._try_fill_residual(
                        tick, head, free_slices, free_memory
                    )
                    if handled:
                        continue
                return
            if rt.spec.memory_required_mb > free_memory:
                return

            selected = [head]
            used_slices = rt.spec.estimated_slices
            used_memory = rt.spec.memory_required_mb
            for candidate in self.queue[1:]:
                candidate_rt = self.runtimes[candidate]
                if tick < candidate_rt.cooldown_until_tick:
                    continue
                candidate_slices = candidate_rt.spec.estimated_slices
                candidate_memory = candidate_rt.spec.memory_required_mb
                if (
                    used_slices + candidate_slices <= self.device_by_id[
                        self.default_device_id
                    ].time_slice_capacity
                    and used_memory + candidate_memory
                    <= self.device_by_id[
                        self.default_device_id
                    ].memory_capacity_mb
                ):
                    selected.append(candidate)
                    used_slices += candidate_slices
                    used_memory += candidate_memory

            selected = sorted(selected, key=self._admission_key)
            for replica_id in selected:
                if replica_id not in self.queue:
                    continue
                if not self._can_admit(replica_id):
                    continue
                self._grant_lease(tick, replica_id)

    def _try_fill_residual(
        self,
        tick: int,
        head: str,
        free_slices: int,
        free_memory: int,
    ) -> bool:
        key = (tick, head, free_slices)
        if key in self._edge_reported:
            return False
        self._edge_reported.add(key)
        head_spec = self.runtimes[head].spec
        candidates = [
            rid
            for rid in self.queue[1:]
            if tick >= self.runtimes[rid].cooldown_until_tick
            and self.runtimes[rid].spec.estimated_slices <= free_slices
            and self.runtimes[rid].spec.memory_required_mb <= free_memory
        ][: self.config.residual_fill_max_candidates]

        best_ids: list[str] = []
        best_slices = 0
        best_score = -1.0
        best_order: tuple[float, float, str] | None = None

        def objective(ids: list[str]) -> tuple[int, float, tuple[float, float, str]]:
            total_slices = sum(
                self.runtimes[rid].spec.estimated_slices for rid in ids
            )
            total_score = sum(
                self._priority_score(rid, tick) for rid in ids
            )
            ordered = sorted(ids, key=self._admission_key)
            order_key = (
                tuple(self._admission_key(rid) for rid in ordered)
                if ordered
                else ()
            )
            return total_slices, total_score, order_key

        # Exhaustive over the bounded candidate list.  The bound is explicit in
        # configuration so projection cost is predictable for local reruns.
        for count in range(1, len(candidates) + 1):
            for ids in itertools.combinations(candidates, count):
                total_slices = sum(
                    self.runtimes[rid].spec.estimated_slices for rid in ids
                )
                total_memory = sum(
                    self.runtimes[rid].spec.memory_required_mb for rid in ids
                )
                if total_slices > free_slices or total_memory > free_memory:
                    continue
                _, score, order_key = objective(list(ids))
                if (
                    total_slices > best_slices
                    or (
                        total_slices == best_slices
                        and score > best_score
                    )
                    or (
                        total_slices == best_slices
                        and score == best_score
                        and (best_order is None or order_key < best_order)
                    )
                ):
                    best_ids = list(ids)
                    best_slices = total_slices
                    best_score = score
                    best_order = order_key

        if best_ids:
            selected = sorted(best_ids, key=self._admission_key)
            self._emit(
                tick,
                "RESIDUAL_FILL_DECISION",
                head,
                "head_short_by_one_slice_residual_filled_with_combination",
                {
                    "free_time_slices_before": free_slices,
                    "head_needed_time_slices": head_spec.estimated_slices,
                    "shortfall": 1,
                    "decision": "fill_residual_with_combination",
                    "selected_replicas": selected,
                    "filled_time_slices": best_slices,
                    "residual_time_slices_after_fill": free_slices
                    - best_slices,
                    "basis": (
                        "head needs exactly one more slice than the current "
                        "free budget; a bounded combination of other queue "
                        "entries fits without splitting the head lease"
                    ),
                    "head_lease_split": False,
                },
            )
            for replica_id in selected:
                if replica_id in self.queue and self._can_admit(replica_id):
                    self._grant_lease(tick, replica_id)
            return True

        self._emit(
            tick,
            "RESIDUAL_FILL_DECISION",
            head,
            "no_residual_combination_head_must_wait_for_next_time_slice",
            {
                "free_time_slices_before": free_slices,
                "head_needed_time_slices": head_spec.estimated_slices,
                "shortfall": 1,
                "decision": "wait_for_next_time_slice",
                "selected_replicas": [],
                "filled_time_slices": 0,
                "residual_time_slices_after_fill": free_slices,
                "basis": (
                    "head needs exactly one more slice than the current free "
                    "budget and no combination of other waiting entries can "
                    "fill the residual; the head lease is not split"
                ),
                "head_lease_split": False,
            },
        )
        return False

    def _grant_lease(self, tick: int, replica_id: str) -> None:
        rt = self.runtimes[replica_id]
        spec = rt.spec
        queue_position = self.queue.index(replica_id) + 1
        self.queue.remove(replica_id)
        wait_ticks = 0
        if rt.queued_since_tick is not None:
            wait_ticks = max(0, tick - rt.queued_since_tick)
        rt.total_wait_ticks += wait_ticks
        rt.max_wait_ticks = max(rt.max_wait_ticks, rt.total_wait_ticks)
        rt.cumulative_wait_ticks = rt.total_wait_ticks
        rt.queued_since_tick = None
        rt.state = "leased"
        rt.grant_count += 1
        rt.last_grant_tick = tick
        regrant_after = rt.regrant_after_evicted_lease_id
        eviction_to_regrant_ticks = (
            tick - rt.last_eviction_tick
            if regrant_after is not None and rt.last_eviction_tick is not None
            else None
        )
        rt.regrant_after_evicted_lease_id = None
        self._lease_seq += 1
        lease_id = f"L{self._lease_seq:04d}"
        lease = Lease(
            lease_id=lease_id,
            replica_id=replica_id,
            device_id=self.default_device_id,
            start_tick=tick,
            end_tick=tick + spec.estimated_slices,
            time_slices=spec.estimated_slices,
            memory_mb=spec.memory_required_mb,
            retention_weight=spec.retention_weight,
        )
        rt.lease_id = lease_id
        self.active[replica_id] = lease
        self.leases.append(lease)
        self._emit(
            tick,
            "LEASE_GRANTED",
            replica_id,
            "time_slice_and_memory_both_available",
            {
                "lease_id": lease_id,
                "start_tick": tick,
                "end_tick": lease.end_tick,
                "expected_expiry_tick": lease.end_tick,
                "occupied_interval": [tick, lease.end_tick],
                "time_slices": lease.time_slices,
                "memory_mb": lease.memory_mb,
                "retention_weight": lease.retention_weight,
                "admission_order": list(self._admission_key(replica_id)),
                "wait_ticks_before_grant": wait_ticks,
                "queue_position_before_grant": queue_position,
                "regrant_after_evicted_lease_id": regrant_after,
                "eviction_to_regrant_ticks": eviction_to_regrant_ticks,
                "grant_reason": "capacity_and_memory_available",
            },
        )

    def _finalize_open_leases(self) -> None:
        for lease in self.active.values():
            lease.actual_end_tick = lease.end_tick
            if lease.status == "active":
                lease.status = "open_at_horizon"
            elif lease.status == "overdue":
                lease.status = "overdue_at_horizon"

    # ------------------------------------------------------------------
    # Derived statistics
    def _build_utilization(self) -> list[dict[str, Any]]:
        device = self.device_by_id[self.default_device_id]
        rows: list[dict[str, Any]] = []
        for tick in range(0, self.end_tick + 1):
            active = [
                lease
                for lease in self.leases
                if lease.start_tick <= tick
                < (
                    lease.actual_end_tick
                    if lease.actual_end_tick is not None
                    else lease.end_tick
                )
            ]
            slice_sum = sum(lease.time_slices for lease in active)
            memory_sum = sum(lease.memory_mb for lease in active)
            rows.append(
                {
                    "version": self.config.ledger_version,
                    "device_id": device.device_id,
                    "tick": tick,
                    "time_slice_capacity": device.time_slice_capacity,
                    "occupied_time_slices": slice_sum,
                    "remaining_time_slices": device.time_slice_capacity
                    - slice_sum,
                    "time_slice_utilization": (
                        slice_sum / device.time_slice_capacity
                    ),
                    "memory_capacity_mb": device.memory_capacity_mb,
                    "occupied_memory_mb": memory_sum,
                    "remaining_memory_mb": device.memory_capacity_mb
                    - memory_sum,
                    "memory_utilization": (
                        memory_sum / device.memory_capacity_mb
                    ),
                    "active_leases": [lease.lease_id for lease in active],
                    "active_replicas": [lease.replica_id for lease in active],
                }
            )
        return rows

    def audit_capacity(self) -> dict[str, Any]:
        device = self.device_by_id[self.default_device_id]
        violations: list[dict[str, Any]] = []
        max_slice = 0
        max_memory = 0
        for row in self._build_utilization():
            if row["occupied_time_slices"] > device.time_slice_capacity:
                violations.append(
                    {
                        "code": 3001,
                        "tick": row["tick"],
                        "device_id": device.device_id,
                        "kind": "time_slices",
                        "occupied": row["occupied_time_slices"],
                        "capacity": device.time_slice_capacity,
                    }
                )
            if row["occupied_memory_mb"] > device.memory_capacity_mb:
                violations.append(
                    {
                        "code": 3001,
                        "tick": row["tick"],
                        "device_id": device.device_id,
                        "kind": "memory",
                        "occupied": row["occupied_memory_mb"],
                        "capacity": device.memory_capacity_mb,
                    }
                )
            max_slice = max(max_slice, row["occupied_time_slices"])
            max_memory = max(max_memory, row["occupied_memory_mb"])
        return {
            "ok": not violations,
            "code": 3001 if violations else 0,
            "device_id": device.device_id,
            "violations": violations,
            "max_occupied_time_slices": max_slice,
            "time_slice_capacity": device.time_slice_capacity,
            "max_occupied_memory_mb": max_memory,
            "memory_capacity_mb": device.memory_capacity_mb,
        }

    def _build_summary(self, capacity_audit: dict[str, Any]) -> dict[str, Any]:
        type_counts: dict[str, int] = defaultdict(int)
        for event in self.events:
            type_counts[event.event_type] += 1
        wait_rows = []
        for rt in self.runtimes.values():
            wait_rows.append(
                {
                    "replica_id": rt.spec.replica_id,
                    "scanner_group": rt.spec.scanner_group,
                    "total_wait_ticks": rt.waited_ticks_at(self.end_tick),
                    "max_wait_ticks": rt.max_wait_ticks,
                    "grant_count": rt.grant_count,
                    "eviction_count": rt.eviction_count,
                    "state_at_horizon": rt.state,
                    "cooldown_until_tick": rt.cooldown_until_tick,
                }
            )
        used_ticks = [
            row for row in self._build_utilization() if row["active_leases"]
        ]
        requeue_events = [
            event for event in self.events if event.event_type == "REQUEUE_INSERTED"
        ]
        queue_reorder_audit = {
            "requeue_event_count": len(requeue_events),
            "all_replay_orders_match": all(
                event.payload.get("replay_order_match") is True
                for event in requeue_events
            ),
            "all_no_duplicate_lease": all(
                event.payload.get("no_duplicate_lease") is True
                for event in requeue_events
            ),
            "all_no_replica_loss": all(
                event.payload.get("no_replica_loss") is True
                for event in requeue_events
            ),
        }
        return {
            "version": self.config.ledger_version,
            "seed": self.event_stream.get("seed"),
            "device_id": self.default_device_id,
            "simulation_end_tick": self.end_tick,
            "event_counts": dict(type_counts),
            "replicas": wait_rows,
            "capacity_audit": capacity_audit,
            "active_lease_count_at_horizon": len(self.active),
            "leases_created": len(self.leases),
            "capacity_used_ticks": len(used_ticks),
            "queue_reorder_audit": queue_reorder_audit,
        }


def run_kernel(
    config: LabConfig,
    replicas: list[ReplicaSpec],
    devices: list[DeviceSpec],
    event_stream: dict[str, Any],
) -> KernelResult:
    return LeaseKernel(config, replicas, devices, event_stream).run()

