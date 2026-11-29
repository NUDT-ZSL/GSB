"""Single-card residency scheduler, arbitration and allocation auditing."""

from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Any, Iterable

from .catalog import Catalog
from .generator import generate_peak_requests, validate_events
from .request_model import Request
from .summary import build_output_summary


class SimulationError(RuntimeError):
    pass


class Simulator:
    """Event-driven residency simulator.

    A logical time contains one batch. Shared layer parameters persist between
    batches; private parameters and request activations are released at the end
    of the batch while the shared residency table remains live.
    """

    def __init__(
        self,
        catalog: Catalog,
        requests: Iterable[Request],
        events: Iterable[dict[str, Any]] | None = None,
        seed: int | None = None,
    ) -> None:
        self.catalog = catalog
        self.seed = seed if seed is not None else (catalog.source_seed or 0)
        self.requests = list(requests)
        self.request_by_id = {request.request_id: request for request in self.requests}
        if len(self.request_by_id) != len(self.requests):
            raise SimulationError("请求标识必须唯一")
        self.input_events = validate_events(events or [], catalog)
        self._add_missing_peak_requests()

        self.active_version_by_domain: dict[str, str] = {}
        self.resident: dict[str, dict[str, Any]] = {}
        self.free_slots: list[int] = list(range(catalog.shared_slot_capacity))
        heapq.heapify(self.free_slots)

        self.total_memory = 0
        self.batch: dict[str, dict[str, Any]] = {}
        self.batch_domain_usage: dict[str, int] = {
            domain: 0 for domain in catalog.domains
        }

        self.allocations: list[dict[str, Any]] = []
        self.shared_lifecycle: list[dict[str, Any]] = []
        self.version_switches: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self.final_decision_by_request: dict[str, dict[str, Any]] = {}
        self.execution_records: list[dict[str, Any]] = []
        self.event_log: list[dict[str, Any]] = []
        self.memory_curve: list[dict[str, Any]] = []
        self.time_records: list[dict[str, Any]] = []

        self.event_seq = 0
        self.allocation_seq = 0
        self.lifecycle_seq = 0
        self.switch_seq = 0
        self.decision_seq = 0
        self.attempt_count: dict[str, int] = defaultdict(int)
        self.queue: list[str] = []

        self.current_time = 0
        self.time_peak_usage = 0
        self.time_start_usage = 0
        self.time_admitted: list[str] = []
        self.time_waiting: list[str] = []
        self.time_rejected: list[str] = []

    # ------------------------------------------------------------------
    # Setup helpers
    # ------------------------------------------------------------------
    def _add_missing_peak_requests(self) -> None:
        existing_ids = set(self.request_by_id)
        for event in self.input_events:
            if event["kind"] != "request_peak":
                continue
            origin = f"peak:{event['event_id']}"
            generated = [
                request
                for request in self.requests
                if request.origin == origin
            ]
            if generated:
                continue
            for request in generate_peak_requests(
                self.seed,
                event["event_id"],
                event["time"],
                event["domain"],
                event["count"],
            ):
                if request.request_id in existing_ids:
                    raise SimulationError(
                        f"高峰事件生成重复请求: {request.request_id}"
                    )
                self.requests.append(request)
                self.request_by_id[request.request_id] = request
                existing_ids.add(request.request_id)

    # ------------------------------------------------------------------
    # Snapshot and event primitives
    # ------------------------------------------------------------------
    def _next_event_seq(self) -> int:
        self.event_seq += 1
        return self.event_seq

    def _resident_state(self) -> list[dict[str, Any]]:
        active_versions = sorted(set(self.active_version_by_domain.values()))
        state = []
        for group_id in sorted(self.resident):
            entry = self.resident[group_id]
            state.append(
                {
                    "group_id": group_id,
                    "slot": entry["slot"],
                    "parameter_bytes": entry["parameter_bytes"],
                    "ref_count": entry["ref_count"],
                    "referencing_active_versions": [
                        version_id
                        for version_id in active_versions
                        if group_id
                        in self.catalog.versions[version_id].groups
                    ],
                    "loaded_at_time": entry["loaded_at_time"],
                    "load_event_seq": entry["load_event_seq"],
                }
            )
        return state

    def _snapshot(self) -> dict[str, Any]:
        return {
            "time": self.current_time,
            "memory_used_bytes": self.total_memory,
            "device_memory_bytes": self.catalog.device_memory_bytes,
            "active_version_by_domain": dict(
                sorted(self.active_version_by_domain.items())
            ),
            "active_versions": sorted(set(self.active_version_by_domain.values())),
            "resident_shared": self._resident_state(),
            "shared_slots_used": len(self.resident),
            "shared_slots_total": self.catalog.shared_slot_capacity,
            "shared_slots_free": sorted(self.free_slots),
            "batch_request_ids": sorted(self.batch),
            "batch_domain_usage_bytes": dict(
                sorted(self.batch_domain_usage.items())
            ),
            "queue_request_ids": list(self.queue),
        }

    def _record_event(
        self,
        event_seq: int,
        event_id: str,
        kind: str,
        before: dict[str, Any],
        after: dict[str, Any],
        details: dict[str, Any] | None = None,
    ) -> None:
        self.event_log.append(
            {
                "event_seq": event_seq,
                "time": self.current_time,
                "event_id": event_id,
                "kind": kind,
                "before": before,
                "after": after,
                "details": details or {},
            }
        )

    def _allocate(
        self,
        *,
        event_seq: int,
        op: str,
        kind: str,
        delta_bytes: int,
        reason: str,
        request_id: str | None = None,
        group_id: str | None = None,
        slot: int | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        if delta_bytes < 0 and self.total_memory + delta_bytes < 0:
            raise SimulationError("显存释放记录导致占用为负")
        self.total_memory += delta_bytes
        self.time_peak_usage = max(self.time_peak_usage, self.total_memory)
        self.allocation_seq += 1
        record = {
            "seq": self.allocation_seq,
            "event_seq": event_seq,
            "time": self.current_time,
            "op": op,
            "kind": kind,
            "request_id": request_id,
            "group_id": group_id,
            "version": version,
            "slot": slot,
            "delta_bytes": delta_bytes,
            "reason": reason,
            "usage_after_bytes": self.total_memory,
        }
        self.allocations.append(record)
        return record

    # ------------------------------------------------------------------
    # Version switching and reference counts
    # ------------------------------------------------------------------
    def _project_reclaimable(
        self, prospective_active: dict[str, str]
    ) -> list[str]:
        active_versions = set(prospective_active.values())
        reclaimable = []
        for group_id in self.resident:
            expected = self.catalog.active_ref_count(
                group_id, active_versions
            )
            if expected == 0:
                reclaimable.append(group_id)
        return sorted(reclaimable)

    def _reclaim_group(
        self, group_id: str, event_seq: int, reason: str
    ) -> dict[str, Any]:
        entry = self.resident.pop(group_id)
        heapq.heappush(self.free_slots, entry["slot"])
        self._allocate(
            event_seq=event_seq,
            op="reclaim",
            kind="shared_param",
            delta_bytes=-entry["parameter_bytes"],
            reason=reason,
            group_id=group_id,
            slot=entry["slot"],
        )
        self.lifecycle_seq += 1
        lifecycle = {
            "seq": self.lifecycle_seq,
            "event_seq": event_seq,
            "time": self.current_time,
            "action": "reclaim",
            "group_id": group_id,
            "slot": entry["slot"],
            "parameter_bytes": entry["parameter_bytes"],
            "ref_count": 0,
            "active_versions": sorted(
                set(self.active_version_by_domain.values())
            ),
            "reason": reason,
        }
        self.shared_lifecycle.append(lifecycle)
        return {
            "group_id": group_id,
            "slot": entry["slot"],
            "parameter_bytes": entry["parameter_bytes"],
            "loaded_at_time": entry["loaded_at_time"],
            "load_event_seq": entry["load_event_seq"],
        }

    def _update_refs_and_reclaim(
        self, event_seq: int, reason: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        active_versions = set(self.active_version_by_domain.values())
        reclaimed: list[dict[str, Any]] = []
        retained: list[dict[str, Any]] = []
        for group_id in sorted(list(self.resident)):
            expected = self.catalog.active_ref_count(
                group_id, active_versions
            )
            if expected == 0:
                reclaimed.append(self._reclaim_group(group_id, event_seq, reason))
            else:
                self.resident[group_id]["ref_count"] = expected
                retained.append(
                    {
                        "group_id": group_id,
                        "slot": self.resident[group_id]["slot"],
                        "ref_count": expected,
                        "referencing_active_versions": sorted(
                            version_id
                            for version_id in active_versions
                            if group_id
                            in self.catalog.versions[version_id].groups
                        ),
                    }
                )
        return reclaimed, retained

    def _record_version_switch(
        self,
        domain: str,
        version_id: str,
        trigger: str,
        request_id: str | None = None,
    ) -> str:
        event_seq = self._next_event_seq()
        before = self._snapshot()
        old_version = self.active_version_by_domain.get(domain)
        changed = old_version != version_id
        self.active_version_by_domain[domain] = version_id
        event_id = f"SW-{self.switch_seq + 1:04d}"
        reason = (
            "explicit_event" if trigger == "explicit" else "request_selected_version"
        )
        reclaimed, retained = self._update_refs_and_reclaim(event_seq, reason)
        after = self._snapshot()
        self.switch_seq += 1

        active_versions = sorted(set(self.active_version_by_domain.values()))
        reconciliation = []
        for group_id in sorted(self.resident):
            expected = self.catalog.active_ref_count(
                group_id, active_versions
            )
            actual = self.resident[group_id]["ref_count"]
            reconciliation.append(
                {
                    "group_id": group_id,
                    "expected_ref_count": expected,
                    "recorded_ref_count": actual,
                    "match": expected == actual,
                }
            )
        zero_ref_residents = [
            group_id
            for group_id in self.resident
            if self.catalog.active_ref_count(group_id, active_versions) == 0
        ]
        switch_record = {
            "switch_id": event_id,
            "event_seq": event_seq,
            "time": self.current_time,
            "trigger": trigger,
            "request_id": request_id,
            "domain": domain,
            "from_version": old_version,
            "to_version": version_id,
            "changed": changed,
            "active_versions": active_versions,
            "reclaimed": reclaimed,
            "retained": retained,
            "residency_after": self._resident_state(),
            "slot_count_after": len(self.resident),
            "slot_capacity": self.catalog.shared_slot_capacity,
            "refcount_reconciliation": reconciliation,
            "zero_ref_residents_after": zero_ref_residents,
        }
        self.version_switches.append(switch_record)
        self._record_event(
            event_seq,
            event_id,
            "version_switch",
            before,
            after,
            {
                "trigger": trigger,
                "request_id": request_id,
                "domain": domain,
                "from_version": old_version,
                "to_version": version_id,
                "changed": changed,
                "reclaimed_group_ids": [
                    item["group_id"] for item in reclaimed
                ],
                "retained_group_ids": [
                    item["group_id"] for item in retained
                ],
            },
        )
        return event_id

    # ------------------------------------------------------------------
    # Request evaluation and execution
    # ------------------------------------------------------------------
    def _protected_floor_for(self, domain: str) -> int:
        protected = 0
        for other_domain in self.catalog.domains:
            if other_domain == domain:
                continue
            floor = self.catalog.floor_quotas.get(other_domain, 0)
            used = self.batch_domain_usage.get(other_domain, 0)
            protected += max(0, floor - used)
        return protected

    def _evaluate_candidate(
        self,
        request: Request,
        version_id: str,
        prospective_active: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if prospective_active is None:
            prospective_active = dict(self.active_version_by_domain)
            prospective_active[request.domain] = version_id
        model = self.catalog.versions[version_id]
        required_groups = model.groups
        reclaimable = self._project_reclaimable(prospective_active)
        reclaimable_set = set(reclaimable)
        resident_after = {
            group_id
            for group_id in self.resident
            if group_id not in reclaimable_set
        }

        shared_hits = [
            group_id
            for group_id in model.shared_groups
            if group_id in resident_after
        ]
        shared_misses = [
            group_id
            for group_id in model.shared_groups
            if group_id not in resident_after
        ]
        private_groups = list(model.private_groups)
        reclaimable_bytes = sum(
            self.catalog.groups[group_id].parameter_bytes
            for group_id in reclaimable
        )
        total_after_cleanup = self.total_memory - reclaimable_bytes
        shared_increment_bytes = sum(
            self.catalog.groups[group_id].parameter_bytes
            for group_id in shared_misses
        )
        private_param_bytes = sum(
            self.catalog.groups[group_id].parameter_bytes
            for group_id in private_groups
        )
        activation_bytes = self.catalog.activation_bytes(
            version_id, request.input_length
        )
        increment_bytes = (
            shared_increment_bytes + private_param_bytes + activation_bytes
        )

        free_slots_after = (
            self.catalog.shared_slot_capacity
            - (len(self.resident) - len(reclaimable))
        )
        slot_shortage = len(shared_misses) > free_slots_after
        protected_floor = self._protected_floor_for(request.domain)
        available_before = self.catalog.device_memory_bytes - self.total_memory
        available_after_cleanup = (
            self.catalog.device_memory_bytes - total_after_cleanup
        )
        available_for_candidate = available_after_cleanup - protected_floor
        memory_shortage = increment_bytes > available_for_candidate

        required_parameter_bytes = sum(
            self.catalog.groups[group_id].parameter_bytes
            for group_id in required_groups
        )
        single_request_floor = required_parameter_bytes + activation_bytes
        unsatisfiable_memory = (
            single_request_floor > self.catalog.device_memory_bytes
        )
        unsatisfiable_slots = (
            len(model.shared_groups)
            > self.catalog.shared_slot_capacity
        )

        if unsatisfiable_memory:
            reason_code = "UNSATISFIABLE_REQUEST_MEMORY"
        elif unsatisfiable_slots:
            reason_code = "UNSATISFIABLE_SHARED_SLOTS"
        elif slot_shortage:
            reason_code = "SHARED_SLOT_EXHAUSTED"
        elif memory_shortage:
            if increment_bytes > available_after_cleanup:
                reason_code = "DEVICE_MEMORY_EXHAUSTED"
            else:
                reason_code = "DOMAIN_FLOOR_PROTECTED"
        else:
            reason_code = "FITS"

        allowed = reason_code == "FITS"
        return {
            "allowed": allowed,
            "reason_code": reason_code,
            "reclaimable_group_ids": reclaimable,
            "shared_hits": shared_hits,
            "shared_misses": shared_misses,
            "private_groups": private_groups,
            "shared_increment_bytes": shared_increment_bytes,
            "private_param_bytes": private_param_bytes,
            "activation_bytes": activation_bytes,
            "increment_bytes": increment_bytes,
            "reclaimable_bytes": reclaimable_bytes,
            "total_after_cleanup_bytes": total_after_cleanup,
            "available_memory_bytes": available_before,
            "available_after_cleanup_bytes": available_after_cleanup,
            "available_for_candidate_bytes": available_for_candidate,
            "protected_floor_bytes": protected_floor,
            "slot_shortage": slot_shortage,
            "free_slots_after_cleanup": free_slots_after,
            "unsatisfiable_memory": unsatisfiable_memory,
            "unsatisfiable_slots": unsatisfiable_slots,
        }

    def _load_group_shared(
        self, group_id: str, event_seq: int, version_id: str
    ) -> None:
        if not self.free_slots:
            raise SimulationError("内部错误：共享驻留槽位不足")
        group = self.catalog.groups[group_id]
        slot = heapq.heappop(self.free_slots)
        active_versions = set(self.active_version_by_domain.values())
        ref_count = self.catalog.active_ref_count(group_id, active_versions)
        self.resident[group_id] = {
            "slot": slot,
            "parameter_bytes": group.parameter_bytes,
            "ref_count": ref_count,
            "loaded_at_time": self.current_time,
            "load_event_seq": event_seq,
        }
        self._allocate(
            event_seq=event_seq,
            op="load",
            kind="shared_param",
            delta_bytes=group.parameter_bytes,
            reason="shared_residency_load",
            group_id=group_id,
            slot=slot,
            version=version_id,
        )
        self.lifecycle_seq += 1
        self.shared_lifecycle.append(
            {
                "seq": self.lifecycle_seq,
                "event_seq": event_seq,
                "time": self.current_time,
                "action": "load",
                "group_id": group_id,
                "slot": slot,
                "parameter_bytes": group.parameter_bytes,
                "ref_count": ref_count,
                "version": version_id,
                "active_versions": sorted(active_versions),
                "reason": "shared_residency_load",
            }
        )

    def _execute_request(
        self,
        request: Request,
        version_id: str,
        evaluation: dict[str, Any],
        auto_switch_event_id: str | None,
    ) -> dict[str, Any]:
        event_seq = self._next_event_seq()
        before = self._snapshot()
        model = self.catalog.versions[version_id]
        self.attempt_count[request.request_id] += 1
        attempt = self.attempt_count[request.request_id]
        loaded_shared: list[dict[str, Any]] = []
        loaded_private: list[dict[str, Any]] = []

        for group_id in model.shared_groups:
            if group_id in self.resident:
                continue
            self._load_group_shared(group_id, event_seq, version_id)
            entry = self.resident[group_id]
            loaded_shared.append(
                {
                    "group_id": group_id,
                    "slot": entry["slot"],
                    "parameter_bytes": entry["parameter_bytes"],
                    "ref_count": entry["ref_count"],
                }
            )

        private_total = 0
        for group_id in model.private_groups:
            group = self.catalog.groups[group_id]
            allocation = self._allocate(
                event_seq=event_seq,
                op="load",
                kind="private_param",
                delta_bytes=group.parameter_bytes,
                reason="private_layer_load",
                request_id=request.request_id,
                group_id=group_id,
                version=version_id,
            )
            private_total += group.parameter_bytes
            loaded_private.append(
                {
                    "group_id": group_id,
                    "parameter_bytes": group.parameter_bytes,
                    "allocation_seq": allocation["seq"],
                }
            )

        activation_bytes = self.catalog.activation_bytes(
            version_id, request.input_length
        )
        activation_allocation = self._allocate(
            event_seq=event_seq,
            op="load",
            kind="activation",
            delta_bytes=activation_bytes,
            reason="request_activation_peak",
            request_id=request.request_id,
            version=version_id,
        )

        shared_hits = [
            group_id
            for group_id in model.shared_groups
            if group_id not in {item["group_id"] for item in loaded_shared}
        ]
        request_bytes = private_total + activation_bytes
        incremental_memory_bytes = (
            evaluation["shared_increment_bytes"]
            + private_total
            + activation_bytes
        )
        self.batch_domain_usage[request.domain] = (
            self.batch_domain_usage.get(request.domain, 0) + request_bytes
        )
        self.batch[request.request_id] = {
            "request": request,
            "version": version_id,
            "private_total_bytes": private_total,
            "activation_bytes": activation_bytes,
            "private_allocations": [
                item["allocation_seq"] for item in loaded_private
            ],
            "activation_allocation": activation_allocation["seq"],
        }
        output_summary = build_output_summary(
            request, version_id, model.groups
        )
        decision_seq = len(self.decisions) + 1
        floor = self.catalog.floor_quotas.get(request.domain, 0)
        floor_consumed = min(
            private_total + activation_bytes,
            max(0, floor - (self.batch_domain_usage[request.domain]
                            - request_bytes)),
        )
        decision = {
            "decision_seq": decision_seq,
            "request_id": request.request_id,
            "attempt": attempt,
            "time": self.current_time,
            "event_seq": event_seq,
            "status": "EXECUTE",
            "final": True,
            "origin": request.origin,
            "domain": request.domain,
            "deadline_level": request.deadline_level,
            "deadline_time": request.deadline_time,
            "selected_version": version_id,
            "candidate_versions": [
                model.version
                for model in self.catalog.rank_versions(
                    request.domain, request.deadline_level
                )
            ],
            "required_groups": list(model.groups),
            "shared_hits": shared_hits,
            "shared_loads": loaded_shared,
            "private_loads": loaded_private,
            "memory": {
                "shared_increment_bytes": evaluation[
                    "shared_increment_bytes"
                ],
                "private_param_bytes": private_total,
                "activation_bytes": activation_bytes,
                "increment_bytes": incremental_memory_bytes,
                "total_after_bytes": self.total_memory,
            },
            "available_memory_bytes": evaluation["available_memory_bytes"],
            "floor_quota_bytes": floor,
            "floor_quota_consumed_bytes": floor_consumed,
            "floor_remaining_before_bytes": max(
                0,
                floor
                - (self.batch_domain_usage[request.domain] - request_bytes),
            ),
            "protected_floor_bytes": evaluation["protected_floor_bytes"],
            "reason_code": "ADMITTED",
            "reason": "admitted_within_slots_memory_and_floor_quota",
            "auto_switch_event_id": auto_switch_event_id,
            "output_summary": output_summary,
        }
        self.decisions.append(decision)
        self.final_decision_by_request[request.request_id] = decision
        self.execution_records.append(decision)
        self.time_admitted.append(request.request_id)
        after = self._snapshot()
        self._record_event(
            event_seq,
            f"REQ-{request.request_id}",
            "request_execute",
            before,
            after,
            {
                "decision_seq": decision_seq,
                "status": "EXECUTE",
                "selected_version": version_id,
                "shared_hit_count": len(shared_hits),
                "shared_load_count": len(loaded_shared),
                "private_load_count": len(loaded_private),
                "auto_switch_event_id": auto_switch_event_id,
            },
        )
        return decision

    def _record_non_execute_decision(
        self,
        request: Request,
        ranked_versions: list[str],
        selected_version: str | None,
        evaluation: dict[str, Any] | None,
        status: str,
        reason_code: str,
        reason: str,
    ) -> dict[str, Any]:
        event_seq = self._next_event_seq()
        before = self._snapshot()
        self.attempt_count[request.request_id] += 1
        attempt = self.attempt_count[request.request_id]
        decision_seq = len(self.decisions) + 1
        floor = self.catalog.floor_quotas.get(request.domain, 0)
        model = (
            self.catalog.versions[selected_version]
            if selected_version is not None
            else None
        )
        memory_eval = evaluation or {
            "shared_increment_bytes": 0,
            "private_param_bytes": 0,
            "activation_bytes": 0,
            "increment_bytes": 0,
            "shared_hits": [],
            "shared_misses": [],
            "private_groups": [],
            "available_memory_bytes": (
                self.catalog.device_memory_bytes - self.total_memory
            ),
            "available_after_cleanup_bytes": (
                self.catalog.device_memory_bytes - self.total_memory
            ),
            "protected_floor_bytes": 0,
        }
        decision = {
            "decision_seq": decision_seq,
            "request_id": request.request_id,
            "attempt": attempt,
            "time": self.current_time,
            "event_seq": event_seq,
            "status": status,
            "final": status == "REJECT",
            "origin": request.origin,
            "domain": request.domain,
            "deadline_level": request.deadline_level,
            "deadline_time": request.deadline_time,
            "selected_version": selected_version,
            "candidate_versions": list(ranked_versions),
            "required_groups": list(model.groups) if model else [],
            "shared_hits": list(memory_eval.get("shared_hits", [])),
            "shared_loads": [],
            "private_loads": [
                {
                    "group_id": group_id,
                    "parameter_bytes": self.catalog.groups[group_id].parameter_bytes,
                }
                for group_id in memory_eval.get("private_groups", [])
            ],
            "memory": {
                "shared_increment_bytes": memory_eval[
                    "shared_increment_bytes"
                ],
                "private_param_bytes": memory_eval["private_param_bytes"],
                "activation_bytes": memory_eval["activation_bytes"],
                "increment_bytes": memory_eval["increment_bytes"],
                "total_after_bytes": self.total_memory,
            },
            "available_memory_bytes": memory_eval["available_memory_bytes"],
            "floor_quota_bytes": floor,
            "floor_quota_consumed_bytes": 0,
            "floor_remaining_before_bytes": max(
                0, floor - self.batch_domain_usage.get(request.domain, 0)
            ),
            "protected_floor_bytes": memory_eval["protected_floor_bytes"],
            "reason_code": reason_code,
            "reason": reason,
            "auto_switch_event_id": None,
            "output_summary": None,
        }
        self.decisions.append(decision)
        if status == "REJECT":
            self.final_decision_by_request[request.request_id] = decision
            self.time_rejected.append(request.request_id)
        else:
            self.time_waiting.append(request.request_id)
        after = self._snapshot()
        self._record_event(
            event_seq,
            f"REQ-{request.request_id}",
            "request_wait" if status == "WAIT" else (
                "request_queue" if status == "QUEUE" else "request_reject"
            ),
            before,
            after,
            {
                "decision_seq": decision_seq,
                "status": status,
                "selected_version": selected_version,
                "reason_code": reason_code,
            },
        )
        return decision

    def _attempt_request(self, request: Request) -> dict[str, Any]:
        ranked_models = self.catalog.rank_versions(
            request.domain, request.deadline_level
        )
        ranked_ids = [model.version for model in ranked_models]
        if not ranked_models:
            return self._record_non_execute_decision(
                request,
                ranked_ids,
                None,
                None,
                "REJECT",
                "NO_COMPATIBLE_VERSION",
                f"数据域 {request.domain} 无适配模型版本",
            )
        selected = ranked_models[0].version
        prospective_active = dict(self.active_version_by_domain)
        prospective_active[request.domain] = selected
        first_eval = self._evaluate_candidate(
            request, selected, prospective_active
        )

        if first_eval["allowed"]:
            auto_switch_event_id = None
            if self.active_version_by_domain.get(request.domain) != selected:
                auto_switch_event_id = self._record_version_switch(
                    request.domain,
                    selected,
                    trigger="request",
                    request_id=request.request_id,
                )
            evaluation = self._evaluate_candidate(request, selected)
            if evaluation["allowed"]:
                return self._execute_request(
                    request, selected, evaluation, auto_switch_event_id
                )
            first_eval = evaluation

        reason_code = first_eval["reason_code"]
        if reason_code in {
            "UNSATISFIABLE_REQUEST_MEMORY",
            "UNSATISFIABLE_SHARED_SLOTS",
        }:
            return self._record_non_execute_decision(
                request,
                ranked_ids,
                selected,
                first_eval,
                "REJECT",
                reason_code,
                "请求在单卡显存/槽位约束下不可满足",
            )

        if self.current_time >= request.deadline_time:
            return self._record_non_execute_decision(
                request,
                ranked_ids,
                selected,
                first_eval,
                "REJECT",
                "DEADLINE_EXPIRED",
                f"到达期限时刻仍未获得资源，最后阻塞原因 {reason_code}",
            )

        if reason_code == "DOMAIN_FLOOR_PROTECTED":
            return self._record_non_execute_decision(
                request,
                ranked_ids,
                selected,
                first_eval,
                "WAIT",
                reason_code,
                "其他数据域未用尽的保底配额受保护，不得被高期限请求挤占",
            )
        if reason_code == "SHARED_SLOT_EXHAUSTED":
            return self._record_non_execute_decision(
                request,
                ranked_ids,
                selected,
                first_eval,
                "QUEUE",
                reason_code,
                "共享驻留槽位不足，请求进入等待队列",
            )
        return self._record_non_execute_decision(
            request,
            ranked_ids,
            selected,
            first_eval,
            "QUEUE",
            reason_code,
            "本逻辑时刻显存不足，请求进入下一时刻队列",
        )

    # ------------------------------------------------------------------
    # Event processing and simulation loop
    # ------------------------------------------------------------------
    def _process_explicit_event(
        self, event: dict[str, Any], peak_request_ids: list[str]
    ) -> None:
        event_seq = self._next_event_seq()
        before = self._snapshot()
        if event["kind"] == "version_switch":
            self.active_version_by_domain[event["domain"]] = event["version"]
            old_version = None
            # Reconstruct the old version from the snapshot for reporting.
            old_version = before["active_version_by_domain"].get(
                event["domain"]
            )
            self.active_version_by_domain[event["domain"]] = event["version"]
            reason = "explicit_version_switch_event"
            reclaimed, retained = self._update_refs_and_reclaim(
                event_seq, reason
            )
            after = self._snapshot()
            self.switch_seq += 1
            switch_id = f"SW-{self.switch_seq:04d}"
            self.version_switches.append(
                {
                    "switch_id": switch_id,
                    "event_seq": event_seq,
                    "time": self.current_time,
                    "trigger": "explicit",
                    "request_id": None,
                    "domain": event["domain"],
                    "from_version": old_version,
                    "to_version": event["version"],
                    "changed": old_version != event["version"],
                    "active_versions": sorted(
                        set(self.active_version_by_domain.values())
                    ),
                    "reclaimed": reclaimed,
                    "retained": retained,
                    "residency_after": self._resident_state(),
                    "slot_count_after": len(self.resident),
                    "slot_capacity": self.catalog.shared_slot_capacity,
                    "refcount_reconciliation": [
                        {
                            "group_id": group_id,
                            "expected_ref_count": self.catalog.active_ref_count(
                                group_id,
                                self.active_version_by_domain.values(),
                            ),
                            "recorded_ref_count": self.resident[group_id][
                                "ref_count"
                            ],
                            "match": self.catalog.active_ref_count(
                                group_id,
                                self.active_version_by_domain.values(),
                            )
                            == self.resident[group_id]["ref_count"],
                        }
                        for group_id in sorted(self.resident)
                    ],
                    "zero_ref_residents_after": [
                        group_id
                        for group_id in sorted(self.resident)
                        if self.catalog.active_ref_count(
                            group_id,
                            self.active_version_by_domain.values(),
                        )
                        == 0
                    ],
                }
            )
            self._record_event(
                event_seq,
                event["event_id"],
                "event_version_switch",
                before,
                after,
                {
                    "domain": event["domain"],
                    "from_version": old_version,
                    "to_version": event["version"],
                    "reclaimed_group_ids": sorted(
                        item["group_id"] for item in reclaimed
                    ),
                    "retained_group_ids": sorted(
                        item["group_id"] for item in retained
                    ),
                },
            )
            return

        injected = sorted(
            request_id
            for request_id in peak_request_ids
            if self.request_by_id[request_id].origin
            == f"peak:{event['event_id']}"
        )
        after = self._snapshot()
        self._record_event(
            event_seq,
            event["event_id"],
            "event_request_peak",
            before,
            after,
            {
                "domain": event["domain"],
                "count": event["count"],
                "injected_request_ids": injected,
            },
        )

    def _release_batch(self) -> None:
        if not self.batch:
            return
        event_seq = self._next_event_seq()
        before = self._snapshot()
        released_requests: list[str] = []
        for request_id in sorted(self.batch):
            entry = self.batch[request_id]
            request = entry["request"]
            for group_id in self.catalog.versions[
                entry["version"]
            ].private_groups:
                group = self.catalog.groups[group_id]
                self._allocate(
                    event_seq=event_seq,
                    op="release",
                    kind="private_param",
                    delta_bytes=-group.parameter_bytes,
                    reason="end_of_logical_tick_private_release",
                    request_id=request_id,
                    group_id=group_id,
                    version=entry["version"],
                )
            self._allocate(
                event_seq=event_seq,
                op="release",
                kind="activation",
                delta_bytes=-entry["activation_bytes"],
                reason="end_of_logical_tick_activation_release",
                request_id=request_id,
                version=entry["version"],
            )
            self.batch_domain_usage[request.domain] = max(
                0,
                self.batch_domain_usage.get(request.domain, 0)
                - entry["private_total_bytes"]
                - entry["activation_bytes"],
            )
            released_requests.append(request_id)
        self.batch.clear()
        after = self._snapshot()
        self._record_event(
            event_seq,
            f"REL-{self.current_time:04d}",
            "batch_release",
            before,
            after,
            {"released_request_ids": released_requests},
        )

    def _record_time_curve(self) -> None:
        self.memory_curve.append(
            {
                "time": self.current_time,
                "start_bytes": self.time_start_usage,
                "peak_bytes": self.time_peak_usage,
                "post_release_bytes": self.total_memory,
                "device_memory_bytes": self.catalog.device_memory_bytes,
                "over_limit": self.time_peak_usage
                > self.catalog.device_memory_bytes,
                "shared_resident_bytes": sum(
                    entry["parameter_bytes"]
                    for entry in self.resident.values()
                ),
                "shared_slots_used": len(self.resident),
                "shared_slots_total": self.catalog.shared_slot_capacity,
                "admitted_request_ids": list(self.time_admitted),
                "waiting_request_ids": list(self.time_waiting),
                "rejected_request_ids": list(self.time_rejected),
            }
        )

    def run(self) -> dict[str, Any]:
        arrivals: dict[int, list[str]] = defaultdict(list)
        for request in self.requests:
            arrivals[request.arrival_time].append(request.request_id)
        for ids in arrivals.values():
            ids.sort()
        peak_request_ids = sorted(
            request.request_id
            for request in self.requests
            if request.origin.startswith("peak:")
        )

        max_time = max(
            [request.deadline_time for request in self.requests]
            + [event["time"] for event in self.input_events]
            + [0]
        )
        events_by_time: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for event in self.input_events:
            events_by_time[event["time"]].append(event)
        for time in events_by_time:
            events_by_time[time].sort(
                key=lambda item: (
                    item["order"],
                    0 if item["kind"] == "version_switch" else 1,
                    item["event_id"],
                )
            )

        queue: list[str] = []
        for time in range(max_time + 1):
            self.current_time = time
            self.time_start_usage = self.total_memory
            self.time_peak_usage = self.total_memory
            self.time_admitted = []
            self.time_waiting = []
            self.time_rejected = []

            for event in events_by_time.get(time, []):
                self._process_explicit_event(event, peak_request_ids)

            candidates = list(dict.fromkeys(queue + arrivals.get(time, [])))
            candidates.sort(
                key=lambda request_id: (
                    -self.request_by_id[request_id].deadline_level,
                    self.request_by_id[request_id].deadline_time,
                    self.request_by_id[request_id].arrival_time,
                    request_id,
                )
            )
            next_queue: list[str] = []
            for request_id in candidates:
                request = self.request_by_id[request_id]
                decision = self._attempt_request(request)
                if decision["status"] in {"WAIT", "QUEUE"}:
                    next_queue.append(request_id)
            queue = next_queue
            self.queue = list(queue)

            self._release_batch()
            self._record_time_curve()
            self.time_records.append(
                {
                    "time": time,
                    "admitted": list(self.time_admitted),
                    "waiting": list(self.time_waiting),
                    "rejected": list(self.time_rejected),
                    "queue_after": list(queue),
                }
            )

        for request_id in queue:
            request = self.request_by_id[request_id]
            self.current_time = max_time
            self._record_non_execute_decision(
                request,
                [
                    model.version
                    for model in self.catalog.rank_versions(
                        request.domain, request.deadline_level
                    )
                ],
                (
                    self.catalog.rank_versions(
                        request.domain, request.deadline_level
                    )[0].version
                    if self.catalog.rank_versions(
                        request.domain, request.deadline_level
                    )
                    else None
                ),
                None,
                "REJECT",
                "SIMULATION_HORIZON_EXHAUSTED",
                "逻辑时刻推进结束仍未获得资源",
            )

        return self.result()

    # ------------------------------------------------------------------
    # Result packaging
    # ------------------------------------------------------------------
    def _slot_refcount_audit(self) -> dict[str, Any]:
        active_versions = set(self.active_version_by_domain.values())
        rows = []
        for group_id in sorted(self.resident):
            expected = self.catalog.active_ref_count(
                group_id, active_versions
            )
            actual = self.resident[group_id]["ref_count"]
            rows.append(
                {
                    "group_id": group_id,
                    "expected_ref_count": expected,
                    "recorded_ref_count": actual,
                    "match": expected == actual,
                }
            )
        zero_ref = [
            row["group_id"] for row in rows if row["expected_ref_count"] == 0
        ]
        used_slots = sorted(
            entry["slot"] for entry in self.resident.values()
        )
        return {
            "rows": rows,
            "zero_ref_residents": zero_ref,
            "slot_count_matches": len(used_slots) == len(self.resident),
            "slots_unique": len(used_slots) == len(set(used_slots)),
            "slots_within_capacity": all(
                slot < self.catalog.shared_slot_capacity for slot in used_slots
            ),
            "used_slots": used_slots,
            "slot_capacity": self.catalog.shared_slot_capacity,
            "status": (
                "PASS"
                if not zero_ref
                and len(used_slots) == len(self.resident)
                and len(used_slots) == len(set(used_slots))
                and all(
                    slot < self.catalog.shared_slot_capacity
                    for slot in used_slots
                )
                and all(row["match"] for row in rows)
                else "FAIL"
            ),
        }

    def result(self) -> dict[str, Any]:
        final_residency = self._resident_state()
        return {
            "catalog": self.catalog,
            "requests": self.requests,
            "events": self.input_events,
            "decisions": self.decisions,
            "final_decision_by_request": self.final_decision_by_request,
            "execution_records": self.execution_records,
            "allocations": self.allocations,
            "shared_lifecycle": self.shared_lifecycle,
            "version_switches": self.version_switches,
            "event_log": self.event_log,
            "memory_curve": self.memory_curve,
            "time_records": self.time_records,
            "final_residency": final_residency,
            "active_version_by_domain": dict(
                sorted(self.active_version_by_domain.items())
            ),
            "slot_refcount_audit": self._slot_refcount_audit(),
            "total_memory_bytes": self.total_memory,
        }
