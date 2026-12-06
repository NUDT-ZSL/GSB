from __future__ import annotations

import itertools
import math
from collections import defaultdict
from typing import Any

from .config import LabConfig
from .models import DeviceSpec, KernelResult, ReplicaSpec


class ReferenceScheduler:
    """A separately implemented oracle for the lease decision sequence.

    It deliberately does not call or subclass the production kernel.  The
    comparison boundary is a compact list of externally observable decisions.
    """

    def __init__(
        self,
        config: LabConfig,
        replicas: list[ReplicaSpec],
        devices: list[DeviceSpec],
        event_stream: dict[str, Any],
    ):
        self.config = config
        self.replicas = {replica.replica_id: replica for replica in replicas}
        self.device = devices[0]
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
            config.simulation_end_tick,
            last_input_tick + longest_batch,
        )
        self.runtime: dict[str, dict[str, Any]] = {
            replica.replica_id: {
                "state": "idle",
                "queued_since": None,
                "wait_total": 0,
                "cooldown_until": 0,
                "grant_count": 0,
                "eviction_count": 0,
            }
            for replica in replicas
        }
        self.waiting: list[str] = []
        self.live: dict[str, dict[str, Any]] = {}
        self.actions: list[dict[str, Any]] = []
        self._lease_counter = 0
        self._inputs: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for event in event_stream.get("events", []):
            self._inputs[int(event.get("tick", event.get("logical_tick", 0)))].append(
                event
            )
        self._reported_edge: set[tuple[int, str, int]] = set()

    def _waiting_ticks(self, replica_id: str, tick: int) -> int:
        status = self.runtime[replica_id]
        total = int(status["wait_total"])
        if status["state"] == "waiting" and status["queued_since"] is not None:
            total += max(0, tick - int(status["queued_since"]))
        return total

    def _queue_score(self, replica_id: str, tick: int) -> float | None:
        if not self.waiting or replica_id not in self.runtime:
            return None
        return (
            self.config.priority_retention_factor
            * self.replicas[replica_id].retention_weight
            + self.config.priority_wait_factor
            * self._waiting_ticks(replica_id, tick)
        )

    def _queue_sort(self, tick: int) -> None:
        self.waiting.sort(
            key=lambda rid: (
                -(
                    self.config.priority_retention_factor
                    * self.replicas[rid].retention_weight
                    + self.config.priority_wait_factor
                    * self._waiting_ticks(rid, tick)
                ),
                -self.replicas[rid].retention_weight,
                rid,
            )
        )

    def _eviction_score(self, replica_id: str, tick: int) -> float:
        return (
            self.config.eviction_retention_factor
            * self.replicas[replica_id].retention_weight
            + self.config.eviction_wait_factor
            * self._waiting_ticks(replica_id, tick)
        )

    def _free(self) -> tuple[int, int]:
        slices = self.device.time_slice_capacity - sum(
            int(lease["slices"]) for lease in self.live.values()
        )
        memory = self.device.memory_capacity_mb - sum(
            int(lease["memory"]) for lease in self.live.values()
        )
        return slices, memory

    def _action(
        self,
        tick: int,
        kind: str,
        replica_id: str | None,
        reason: str,
        **fields: Any,
    ) -> None:
        self.actions.append(
            {
                "tick": tick,
                "type": kind,
                "replica_id": replica_id,
                "reason": reason,
                **fields,
            }
        )

    def run(self) -> list[dict[str, Any]]:
        for tick in range(0, self.end_tick + 1):
            self._run_tick(tick)
        return self.actions

    def _run_tick(self, tick: int) -> None:
        self._queue_sort(tick)
        raw_events = sorted(
            self._inputs.get(tick, []),
            key=lambda event: (
                {"complete": 0, "renew": 1, "request": 2}.get(
                    str(event.get("type", event.get("event_type"))), 9
                ),
                str(event.get("event_id", "")),
            ),
        )
        for raw in raw_events:
            kind = str(raw.get("type", raw.get("event_type")))
            replica_id = str(raw.get("replica_id"))
            if kind == "complete" and replica_id in self.live:
                lease = self.live.pop(replica_id)
                lease["status"] = "completed"
                lease["actual_end"] = tick
                self.runtime[replica_id]["state"] = "completed"
                self.runtime[replica_id]["queued_since"] = None
            elif kind == "renew" and replica_id in self.live:
                lease = self.live[replica_id]
                if lease["status"] == "active":
                    new_end = int(lease["end"]) + int(
                        raw.get("extra_slices", 1)
                    )
                    extension_ok = True
                    for check_tick in range(int(lease["end"]), new_end):
                        slice_sum = int(lease["slices"])
                        memory_sum = int(lease["memory"])
                        for other_id, other in self.live.items():
                            if other_id == replica_id:
                                continue
                            if int(other["start"]) <= check_tick < int(
                                other["end"]
                            ):
                                slice_sum += int(other["slices"])
                                memory_sum += int(other["memory"])
                        if (
                            slice_sum > self.device.time_slice_capacity
                            or memory_sum > self.device.memory_capacity_mb
                        ):
                            extension_ok = False
                            break
                    if extension_ok:
                        lease["end"] = new_end
                        lease["renewals"] += 1
        for raw in raw_events:
            kind = str(raw.get("type", raw.get("event_type")))
            replica_id = str(raw.get("replica_id"))
            if kind != "request":
                continue
            status = self.runtime[replica_id]
            if status["state"] in {"waiting", "leased", "overdue"}:
                continue
            status["state"] = "waiting"
            status["queued_since"] = tick
            status["cooldown_until"] = 0
            self.waiting.append(replica_id)
            self._queue_sort(tick)

        newly_expired = False
        for replica_id, lease in self.live.items():
            if lease["status"] == "active" and tick >= int(lease["end"]):
                lease["status"] = "overdue"
                lease["expired_at"] = tick
                self.runtime[replica_id]["state"] = "overdue"
                newly_expired = True
                self._action(
                    tick,
                    "LEASE_EXPIRED",
                    replica_id,
                    "lease_expired_without_completion",
                    start_tick=lease["start"],
                    expected_end_tick=lease["end"],
                    interval=[lease["start"], lease["end"]],
                    renewal_count=lease["renewals"],
                )

        self._evictions(tick, newly_expired)
        self._admissions(tick)

    def _evictions(self, tick: int, newly_expired: bool) -> None:
        overdue = [
            rid for rid, lease in self.live.items() if lease["status"] == "overdue"
        ]
        if not overdue:
            return
        ordered = sorted(
            overdue,
            key=lambda rid: (
                self._eviction_score(rid, tick),
                self.replicas[rid].retention_weight,
                rid,
            ),
        )
        waiter = self.waiting[0] if self.waiting else None
        minimum = 1 if newly_expired else 0
        selected: list[str] = []
        removed_slices = 0
        removed_memory = 0
        free_slices, free_memory = self._free()
        for rid in ordered:
            if len(selected) >= minimum:
                if waiter is None:
                    break
                waiter_spec = self.replicas[waiter]
                if (
                    waiter_spec.estimated_slices <= free_slices + removed_slices
                    and waiter_spec.memory_required_mb
                    <= free_memory + removed_memory
                ):
                    break
            selected.append(rid)
            lease = self.live[rid]
            removed_slices += int(lease["slices"])
            removed_memory += int(lease["memory"])
            if waiter is not None:
                waiter_spec = self.replicas[waiter]
                if (
                    waiter_spec.estimated_slices <= free_slices + removed_slices
                    and waiter_spec.memory_required_mb
                    <= free_memory + removed_memory
                ):
                    break
        for rid in selected:
            lease = self.live.pop(rid)
            status = self.runtime[rid]
            status["state"] = "waiting"
            status["queued_since"] = tick
            status["cooldown_until"] = (
                tick + self.config.eviction_cooldown_ticks
            )
            status["eviction_count"] += 1
            lease["status"] = "evicted"
            lease["actual_end"] = tick
            self._action(
                tick,
                "LEASE_EVICTED",
                rid,
                "overdue_lease_evicted_to_free_time_slices_for_waiter",
                eviction_score=self._eviction_score(rid, tick),
                retention_weight=self.replicas[rid].retention_weight,
                waited_ticks=self._waiting_ticks(rid, tick),
                original_interval=[lease["start"], lease["end"]],
                freed_interval=[lease["start"], lease["end"]],
                freed_from_tick=tick,
                freed_until_tick=lease["end"],
                freed_time_slices=lease["slices"],
                freed_memory_mb=lease["memory"],
            )
            prior = list(self.waiting)
            self.waiting.append(rid)
            self._queue_sort(tick)
            position = self.waiting.index(rid) + 1
            replay = sorted(
                prior
                + [rid],
                key=lambda other: (
                    -(
                        self.config.priority_retention_factor
                        * self.replicas[other].retention_weight
                        + self.config.priority_wait_factor
                        * self._waiting_ticks(other, tick)
                    ),
                    -self.replicas[other].retention_weight,
                    other,
                ),
            )
            estimated = self._estimate(rid, tick)
            self._action(
                tick,
                "REQUEUE_INSERTED",
                rid,
                "evicted_replica_reinserted_with_weight_and_waiting_priority",
                queue_position=position,
                queue_length=len(self.waiting),
                priority_score=(
                    self.config.priority_retention_factor
                    * self.replicas[rid].retention_weight
                    + self.config.priority_wait_factor
                    * self._waiting_ticks(rid, tick)
                ),
                waited_ticks=self._waiting_ticks(rid, tick),
                estimated_next_lease_tick=estimated,
                replay_order_match=replay == self.waiting,
                replay_order=replay,
                no_duplicate_lease=(
                    not (set(self.live) & set(self.waiting))
                    and len(self.waiting) == len(set(self.waiting))
                ),
                no_replica_loss=True,
                cooldown_until_tick=status["cooldown_until"],
            )

    def _estimate(self, replica_id: str, start_tick: int) -> int | None:
        active = [
            {
                "slices": lease["slices"],
                "memory": lease["memory"],
                "end": math.inf
                if lease["status"] == "overdue"
                else lease["end"],
            }
            for lease in self.live.values()
        ]
        pending = list(self.waiting)
        for tick in range(start_tick, self.end_tick + 2):
            active = [item for item in active if float(item["end"]) > tick]
            pending.sort(
                key=lambda rid: (
                    -(
                        self.config.priority_retention_factor
                        * self.replicas[rid].retention_weight
                        + self.config.priority_wait_factor
                        * (
                            self.runtime[rid]["wait_total"]
                            + (tick - self.runtime[rid]["queued_since"])
                            if self.runtime[rid]["queued_since"] is not None
                            else self.runtime[rid]["wait_total"]
                        )
                    ),
                    -self.replicas[rid].retention_weight,
                    rid,
                )
            )
            while pending:
                head = pending[0]
                if tick < self.runtime[head]["cooldown_until"]:
                    break
                spec = self.replicas[head]
                if (
                    sum(int(item["slices"]) for item in active)
                    + spec.estimated_slices
                    > self.device.time_slice_capacity
                    or sum(int(item["memory"]) for item in active)
                    + spec.memory_required_mb
                    > self.device.memory_capacity_mb
                ):
                    break
                if head == replica_id:
                    return tick
                pending.pop(0)
                active.append(
                    {
                        "slices": spec.estimated_slices,
                        "memory": spec.memory_required_mb,
                        "end": tick + spec.estimated_slices,
                    }
                )
        return None

    def _admissions(self, tick: int) -> None:
        while self.waiting:
            self._queue_sort(tick)
            head = self.waiting[0]
            status = self.runtime[head]
            if tick < status["cooldown_until"]:
                return
            free_slices, free_memory = self._free()
            spec = self.replicas[head]
            shortfall = spec.estimated_slices - free_slices
            if shortfall > 0:
                if (
                    shortfall == 1
                    and self.config.residual_fill_enabled
                    and self.config.residual_fill_short_by_one_only
                ):
                    if self._fill_residual(tick, head, free_slices, free_memory):
                        continue
                return
            if spec.memory_required_mb > free_memory:
                return

            selected = [head]
            slices_used = spec.estimated_slices
            memory_used = spec.memory_required_mb
            for candidate in self.waiting[1:]:
                candidate_spec = self.replicas[candidate]
                if tick < self.runtime[candidate]["cooldown_until"]:
                    continue
                if (
                    slices_used + candidate_spec.estimated_slices
                    <= self.device.time_slice_capacity
                    and memory_used + candidate_spec.memory_required_mb
                    <= self.device.memory_capacity_mb
                ):
                    selected.append(candidate)
                    slices_used += candidate_spec.estimated_slices
                    memory_used += candidate_spec.memory_required_mb

            for grant_id in sorted(
                selected,
                key=lambda rid: (
                    -self.replicas[rid].retention_weight,
                    rid,
                ),
            ):
                if grant_id not in self.waiting:
                    continue
                grant_free_slices, grant_free_memory = self._free()
                grant_spec = self.replicas[grant_id]
                if (
                    grant_spec.estimated_slices > grant_free_slices
                    or grant_spec.memory_required_mb > grant_free_memory
                ):
                    continue
                self.waiting.remove(grant_id)
                status = self.runtime[grant_id]
                queued_since = status["queued_since"]
                wait_ticks = (
                    max(0, tick - int(queued_since))
                    if queued_since is not None
                    else 0
                )
                status["wait_total"] += wait_ticks
                status["queued_since"] = None
                status["state"] = "leased"
                status["grant_count"] += 1
                self._lease_counter += 1
                lease_id = f"L{self._lease_counter:04d}"
                lease = {
                    "lease_id": lease_id,
                    "start": tick,
                    "end": tick + grant_spec.estimated_slices,
                    "slices": grant_spec.estimated_slices,
                    "memory": grant_spec.memory_required_mb,
                    "status": "active",
                    "renewals": 0,
                }
                self.live[grant_id] = lease
                self._action(
                    tick,
                    "LEASE_GRANTED",
                    grant_id,
                    "time_slice_and_memory_both_available",
                    lease_id=lease_id,
                    start_tick=tick,
                    end_tick=lease["end"],
                    expected_expiry_tick=lease["end"],
                    occupied_interval=[tick, lease["end"]],
                    time_slices=lease["slices"],
                    memory_mb=lease["memory"],
                    retention_weight=grant_spec.retention_weight,
                    admission_order=[
                        -grant_spec.retention_weight,
                        grant_id,
                    ],
                    wait_ticks_before_grant=wait_ticks,
                    grant_reason="capacity_and_memory_available",
                )

    def _fill_residual(
        self,
        tick: int,
        head: str,
        free_slices: int,
        free_memory: int,
    ) -> bool:
        marker = (tick, head, free_slices)
        if marker in self._reported_edge:
            return False
        self._reported_edge.add(marker)
        candidates = [
            rid
            for rid in self.waiting[1:]
            if tick >= self.runtime[rid]["cooldown_until"]
            and self.replicas[rid].estimated_slices <= free_slices
            and self.replicas[rid].memory_required_mb <= free_memory
        ][: self.config.residual_fill_max_candidates]
        best: list[str] = []
        best_slices = 0
        best_score = -1.0
        best_order: tuple[Any, ...] | None = None
        for count in range(1, len(candidates) + 1):
            for combo in itertools.combinations(candidates, count):
                slices = sum(
                    self.replicas[rid].estimated_slices for rid in combo
                )
                memory = sum(
                    self.replicas[rid].memory_required_mb for rid in combo
                )
                if slices > free_slices or memory > free_memory:
                    continue
                score = sum(self._queue_score(rid, tick) or 0.0 for rid in combo)
                order = tuple(
                    (-self.replicas[rid].retention_weight, rid)
                    for rid in sorted(
                        combo,
                        key=lambda rid: (
                            -self.replicas[rid].retention_weight,
                            rid,
                        ),
                    )
                )
                if (
                    slices > best_slices
                    or (slices == best_slices and score > best_score)
                    or (
                        slices == best_slices
                        and score == best_score
                        and (best_order is None or order < best_order)
                    )
                ):
                    best = list(combo)
                    best_slices = slices
                    best_score = score
                    best_order = order
        if not best:
            self._action(
                tick,
                "RESIDUAL_FILL_DECISION",
                head,
                "no_residual_combination_head_must_wait_for_next_time_slice",
                decision="wait_for_next_time_slice",
                residual_time_slices_after_fill=free_slices,
                selected_replicas=[],
            )
            return False
        ordered = sorted(
            best, key=lambda rid: (-self.replicas[rid].retention_weight, rid)
        )
        self._action(
            tick,
            "RESIDUAL_FILL_DECISION",
            head,
            "head_short_by_one_slice_residual_filled_with_combination",
            decision="fill_residual_with_combination",
            selected_replicas=ordered,
            filled_time_slices=best_slices,
            residual_time_slices_after_fill=free_slices - best_slices,
        )
        for rid in ordered:
            if rid in self.waiting:
                # Reuse the same admission mechanics through a one-item local
                # queue to keep the oracle readable and independent.
                self._grant_one(tick, rid)
        return True

    def _grant_one(self, tick: int, replica_id: str) -> None:
        free_slices, free_memory = self._free()
        spec = self.replicas[replica_id]
        if (
            replica_id not in self.waiting
            or spec.estimated_slices > free_slices
            or spec.memory_required_mb > free_memory
        ):
            return
        self.waiting.remove(replica_id)
        status = self.runtime[replica_id]
        wait_ticks = (
            max(0, tick - int(status["queued_since"]))
            if status["queued_since"] is not None
            else 0
        )
        status["wait_total"] += wait_ticks
        status["queued_since"] = None
        status["state"] = "leased"
        status["grant_count"] += 1
        self._lease_counter += 1
        lease_id = f"L{self._lease_counter:04d}"
        lease = {
            "lease_id": lease_id,
            "start": tick,
            "end": tick + spec.estimated_slices,
            "slices": spec.estimated_slices,
            "memory": spec.memory_required_mb,
            "status": "active",
            "renewals": 0,
        }
        self.live[replica_id] = lease
        self._action(
            tick,
            "LEASE_GRANTED",
            replica_id,
            "time_slice_and_memory_both_available",
            lease_id=lease_id,
            start_tick=tick,
            end_tick=lease["end"],
            expected_expiry_tick=lease["end"],
            occupied_interval=[tick, lease["end"]],
            time_slices=lease["slices"],
            memory_mb=lease["memory"],
            retention_weight=spec.retention_weight,
            admission_order=[-spec.retention_weight, replica_id],
            wait_ticks_before_grant=wait_ticks,
            grant_reason="capacity_and_memory_available",
        )


def compare_with_reference(
    kernel_result: KernelResult,
    reference_actions: list[dict[str, Any]],
) -> dict[str, Any]:
    comparable_types = {
        "LEASE_GRANTED",
        "LEASE_EXPIRED",
        "LEASE_EVICTED",
        "REQUEUE_INSERTED",
    }
    kernel_actions = []
    for event in kernel_result.events:
        if event.event_type not in comparable_types:
            continue
        entry = event.as_dict()
        kernel_actions.append(entry)
    reference_actions = [
        action
        for action in reference_actions
        if action.get("type") in comparable_types
    ]
    mismatches: list[dict[str, Any]] = []
    fields_by_type = {
        "LEASE_GRANTED": [
            "start_tick",
            "end_tick",
            "time_slices",
            "memory_mb",
            "retention_weight",
            "wait_ticks_before_grant",
        ],
        "LEASE_EXPIRED": [
            "start_tick",
            "expected_end_tick",
            "interval",
            "renewal_count",
        ],
        "LEASE_EVICTED": [
            "eviction_score",
            "retention_weight",
            "waited_ticks",
            "original_interval",
            "freed_interval",
            "freed_from_tick",
            "freed_until_tick",
            "freed_time_slices",
            "freed_memory_mb",
        ],
        "REQUEUE_INSERTED": [
            "queue_position",
            "queue_length",
            "priority_score",
            "waited_ticks",
            "estimated_next_lease_tick",
            "replay_order_match",
            "no_duplicate_lease",
            "no_replica_loss",
        ],
    }
    max_len = max(len(kernel_actions), len(reference_actions))
    for index in range(max_len):
        kernel = kernel_actions[index] if index < len(kernel_actions) else None
        reference = (
            reference_actions[index] if index < len(reference_actions) else None
        )
        if kernel is None:
            mismatches.append(
                {
                    "index": index,
                    "kernel_event": None,
                    "reference_event": reference,
                    "reason": "kernel is missing an event emitted by reference",
                }
            )
            continue
        if reference is None:
            mismatches.append(
                {
                    "index": index,
                    "kernel_event": kernel,
                    "reference_event": None,
                    "reason": "reference is missing an event emitted by kernel",
                }
            )
            continue
        base_mismatch = None
        if kernel["type"] != reference["type"]:
            base_mismatch = "event type differs"
        elif kernel["tick"] != reference["tick"]:
            base_mismatch = "logical tick differs"
        elif kernel["replica_id"] != reference["replica_id"]:
            base_mismatch = "replica id differs"
        elif kernel["reason"] != reference["reason"]:
            base_mismatch = "reason differs"
        if base_mismatch:
            mismatches.append(
                {
                    "index": index,
                    "kernel_event": kernel,
                    "reference_event": reference,
                    "reason": base_mismatch,
                }
            )
            continue
        for field in fields_by_type.get(kernel["type"], []):
            if kernel.get(field) != reference.get(field):
                kernel_value = kernel.get(field)
                reference_value = reference.get(field)
                if isinstance(kernel_value, float) and isinstance(
                    reference_value, float
                ):
                    if math.isclose(
                        kernel_value, reference_value, abs_tol=1e-9
                    ):
                        continue
                mismatches.append(
                    {
                        "index": index,
                        "kernel_event": kernel,
                        "reference_event": reference,
                        "reason": (
                            f"field '{field}' differs: kernel="
                            f"{kernel_value!r}, reference={reference_value!r}"
                        ),
                    }
                )
                break

    return {
        "code": 4001 if mismatches else 0,
        "consistent": not mismatches,
        "kernel_event_count": len(kernel_actions),
        "reference_event_count": len(reference_actions),
        "matched_event_count": max_len - len(mismatches),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


def run_reference(
    config: LabConfig,
    replicas: list[ReplicaSpec],
    devices: list[DeviceSpec],
    event_stream: dict[str, Any],
) -> list[dict[str, Any]]:
    return ReferenceScheduler(
        config, replicas, devices, event_stream
    ).run()

