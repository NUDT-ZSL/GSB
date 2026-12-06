"""Main deterministic adjudication engine.

The engine is intentionally explicit about event order at each logical second:
completions -> configuration changes -> queue timeouts -> queue dispatch ->
same-time arrivals in stable stream order -> tick snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .scenario import MEMORY_UNIT, Request, ScenarioInput, load_scenario

EPS = 1e-9


@dataclass
class ActiveReservation:
    request: Request
    required_memory_mib: float
    admitted_at_s: int
    finish_time_s: int
    admission_order: int


@dataclass
class QueueEntry:
    request: Request
    required_memory_mib: float
    enqueued_at_s: int
    enqueue_sequence: int


@dataclass
class RunResult:
    scenario: ScenarioInput
    trace: dict[str, Any]
    request_results: list[dict[str, Any]]


class AdjudicationEngine:
    def __init__(self, scenario: ScenarioInput) -> None:
        self.scenario = scenario
        self.capacity = float(scenario.service_memory_mib)
        self.models = scenario.models
        self.timeout_s = scenario.timeout_s

        self.arrival_order_by_id = {
            request.request_id: index for index, request in enumerate(scenario.requests, start=1)
        }
        self.same_time_counters: dict[int, int] = {}

        self.model_balances = {version: 0.0 for version in self.models}
        self.active: dict[str, ActiveReservation] = {}
        self.queue: list[QueueEntry] = []

        self.request_results: list[dict[str, Any]] = []
        self.results_by_id: dict[str, dict[str, Any]] = {}
        self.decision_events: list[dict[str, Any]] = []
        self.ledger_entries: list[dict[str, Any]] = []
        self.wait_events: list[dict[str, Any]] = []
        self.ticks: list[dict[str, Any]] = []
        self.config_impacts: list[dict[str, Any]] = []

        self.decision_seq = 0
        self.ledger_seq = 0
        self.queue_sequence = 0
        self.peak_global_mib = 0.0
        self.peak_time_s = 0
        self.model_peaks_mib = {version: 0.0 for version in self.models}
        self.model_peak_times_s = {version: 0 for version in self.models}

    def total_reserved_mib(self) -> float:
        return sum(self.model_balances.values())

    def free_memory_mib(self) -> float:
        return self.capacity - self.total_reserved_mib()

    def _update_peaks(self, now: int) -> None:
        total = self.total_reserved_mib()
        if total > self.peak_global_mib + EPS:
            self.peak_global_mib = total
            self.peak_time_s = now
        for version, balance in self.model_balances.items():
            if balance > self.model_peaks_mib[version] + EPS:
                self.model_peaks_mib[version] = balance
                self.model_peak_times_s[version] = now

    def _append_ledger(
        self,
        *,
        now: int,
        operation: str,
        model_version: str,
        request_id: str | None = None,
        config_event_id: str | None = None,
        amount_mib: float = 0.0,
        reason: str = "",
    ) -> dict[str, Any]:
        before_model = float(self.model_balances[model_version])
        before_total = self.total_reserved_mib()
        amount = float(amount_mib)
        if operation == "RESERVE":
            signed_change = abs(amount)
        elif operation in {"RELEASE_COMPLETION", "RELEASE_CONFIG_RECLAIM"}:
            signed_change = -abs(amount)
        elif operation == "QUEUE_SLOT_RECLAIM":
            signed_change = 0.0
        else:
            raise ValueError(f"未知账本操作: {operation}")

        after_model = before_model + signed_change
        if after_model < -EPS:
            raise RuntimeError(f"模型 {model_version} 账本出现负预留: {after_model}")
        if abs(after_model) < EPS:
            after_model = 0.0
        self.model_balances[model_version] = after_model
        after_total = self.total_reserved_mib()
        if after_total > self.capacity + EPS:
            raise RuntimeError(f"全局显存超过上限: {after_total} > {self.capacity}")

        self.ledger_seq += 1
        entry = {
            "ledger_seq": self.ledger_seq,
            "time_s": now,
            "operation": operation,
            "model_version": model_version,
            "request_id": request_id,
            "config_event_id": config_event_id,
            "amount_mib": abs(amount),
            "signed_change_mib": signed_change,
            "balance_before_model_mib": before_model,
            "balance_after_model_mib": after_model,
            "balance_before_total_mib": before_total,
            "balance_after_total_mib": after_total,
            "reason": reason,
        }
        self.ledger_entries.append(entry)
        self._update_peaks(now)
        return entry

    def _emit_decision(
        self,
        *,
        now: int,
        request: Request | None,
        action: str,
        reason_code: str,
        required_mib: float = 0.0,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.decision_seq += 1
        event: dict[str, Any] = {
            "decision_seq": self.decision_seq,
            "time_s": now,
            "action": action,
            "reason_code": reason_code,
            "request_id": request.request_id if request is not None else None,
            "arrival_order": self.arrival_order_by_id.get(request.request_id) if request is not None else None,
            "model_version": request.model_version if request is not None else None,
            "tile_count": request.tile_count if request is not None else None,
            "priority": request.priority if request is not None else None,
            "required_memory_mib": required_mib,
            "balance_after_model_mib": self.model_balances.get(request.model_version, 0.0) if request is not None else None,
            "balance_after_total_mib": self.total_reserved_mib(),
            "free_after_mib": self.free_memory_mib(),
        }
        if extra:
            event.update(extra)
        self.decision_events.append(event)
        return event

    def _wait_event(self, now: int, request_id: str, event_type: str, details: dict[str, Any] | None = None) -> None:
        self.wait_events.append(
            {"time_s": now, "request_id": request_id, "event_type": event_type, "details": details or {}}
        )

    def _degradation_suggestion(self, request: Request, required_mib: float) -> dict[str, Any] | None:
        spec = self.models[request.model_version]
        target_version = spec.degrade_to
        if not target_version:
            return None
        target = self.models[target_version]
        degraded_mib = target.estimate_memory_mib(request.tile_count)
        free_now = self.free_memory_mib()
        return {
            "action": "DEGRADE_MODEL",
            "from_model_version": request.model_version,
            "to_model_version": target_version,
            "tile_count": request.tile_count,
            "original_required_memory_mib": required_mib,
            "degraded_required_memory_mib": degraded_mib,
            "memory_saving_mib": required_mib - degraded_mib,
            "current_free_memory_mib": free_now,
            "fits_current_free": degraded_mib <= free_now + EPS,
            "message": (
                f"建议将 {request.model_version} 降级到 {target_version}；"
                f"同瓦片数估算显存由 {required_mib:g} MiB 降至 {degraded_mib:g} MiB。"
            ),
        }

    def _build_result(self, request: Request) -> dict[str, Any]:
        spec = self.models[request.model_version]
        required = spec.estimate_memory_mib(request.tile_count)
        same_time_order = self.same_time_counters.get(request.arrival_time_s, 0) + 1
        self.same_time_counters[request.arrival_time_s] = same_time_order
        free_before = self.free_memory_mib()
        return {
            "request_id": request.request_id,
            "line_number": request.line_number,
            "stream_sequence": request.stream_sequence,
            "arrival_time_s": request.arrival_time_s,
            "arrival_order": self.arrival_order_by_id[request.request_id],
            "same_time_order": same_time_order,
            "device_id": request.device_id,
            "model_version": request.model_version,
            "tile_count": request.tile_count,
            "priority": request.priority,
            "memory_estimate": {
                "formula": "base_memory_mib + tile_count * tile_scale_mib_per_tile",
                "memory_unit": request.memory_unit or MEMORY_UNIT,
                "base_memory_mib": spec.base_memory_mib,
                "tile_scale_mib_per_tile": spec.tile_scale_mib_per_tile,
                "required_memory_mib": required,
                "reported_memory_mib": request.reported_memory_mib,
                "estimate_source": "model_declaration_formula",
            },
            "service_capacity_mib": self.capacity,
            "free_memory_before_decision_mib": free_before,
            "initial_decision": None,
            "decision_reason_code": None,
            "decision_basis": [],
            "final_state": "PENDING",
            "admitted_at_s": None,
            "promoted_at_s": None,
            "completed_at_s": None,
            "released_at_s": None,
            "reserved_memory_mib": None,
            "queue": None,
            "timeout": None,
            "degradation_suggestion": None,
            "config_change": None,
        }

    def _process_completions(self, now: int) -> None:
        due = [reservation for reservation in self.active.values() if reservation.finish_time_s <= now]
        due.sort(key=lambda item: (item.finish_time_s, item.admission_order, item.request.request_id))
        for reservation in due:
            request = reservation.request
            self.active.pop(request.request_id, None)
            ledger_entry = self._append_ledger(
                now=now,
                operation="RELEASE_COMPLETION",
                model_version=request.model_version,
                request_id=request.request_id,
                amount_mib=reservation.required_memory_mib,
                reason=(
                    f"推理完成；预留 {reservation.required_memory_mib:g} MiB，"
                    f"占用时刻 {reservation.admitted_at_s}s 至 {reservation.finish_time_s}s"
                ),
            )
            result = self.results_by_id[request.request_id]
            result["final_state"] = "COMPLETED"
            result["completed_at_s"] = now
            result["released_at_s"] = now
            result["release_ledger_seq"] = ledger_entry["ledger_seq"]
            self._wait_event(now, request.request_id, "COMPLETED", {"released_memory_mib": reservation.required_memory_mib})
            self._emit_decision(
                now=now,
                request=request,
                action="COMPLETE",
                reason_code="INFERENCE_COMPLETED",
                required_mib=reservation.required_memory_mib,
                extra={"ledger_seq": ledger_entry["ledger_seq"]},
            )

    def _event_matches_config_scope(self, request: Request, event_device_id: str | None, versions: list[str]) -> bool:
        if request.model_version not in versions:
            return False
        return event_device_id is None or request.device_id == event_device_id

    def _process_config_events(self, now: int) -> None:
        for event in self.scenario.config_events:
            if event.time_s != now:
                continue
            before_total = self.total_reserved_mib()
            impact: dict[str, Any] = {
                "event_id": event.event_id,
                "time_s": now,
                "event_type": event.event_type,
                "device_id": event.device_id,
                "affected_model_versions": event.affected_model_versions,
                "reason": event.reason,
                "ledger_before_total_mib": before_total,
                "free_before_mib": self.capacity - before_total,
                "affected_active_requests": [],
                "reclaimed_queue_requests": [],
                "released_memory_mib": 0.0,
                "queue_slots_reclaimed": 0,
            }

            active_matches = [
                reservation
                for reservation in self.active.values()
                if self._event_matches_config_scope(reservation.request, event.device_id, event.affected_model_versions)
            ]
            active_matches.sort(key=lambda item: (item.admission_order, item.request.request_id))
            for reservation in active_matches:
                request = reservation.request
                self.active.pop(request.request_id, None)
                ledger_entry = self._append_ledger(
                    now=now,
                    operation="RELEASE_CONFIG_RECLAIM",
                    model_version=request.model_version,
                    request_id=request.request_id,
                    config_event_id=event.event_id,
                    amount_mib=reservation.required_memory_mib,
                    reason=f"配置变更 {event.event_id} 回收在途显存预留：{event.reason}",
                )
                result = self.results_by_id[request.request_id]
                result["final_state"] = "REJECTED_CONFIG_RECLAIM"
                result["released_at_s"] = now
                result["release_ledger_seq"] = ledger_entry["ledger_seq"]
                result["config_change"] = {
                    "event_id": event.event_id,
                    "time_s": now,
                    "scope_device_id": event.device_id,
                    "affected_model_versions": event.affected_model_versions,
                    "released_memory_mib": reservation.required_memory_mib,
                    "ledger_seq": ledger_entry["ledger_seq"],
                    "outcome": "ACTIVE_RESERVATION_RECLAIMED",
                }
                result["decision_basis"].append(
                    f"配置变更 {event.event_id} 命中设备 {event.device_id or 'ALL'} 与模型 "
                    f"{', '.join(event.affected_model_versions)}；该在途请求预留 "
                    f"{reservation.required_memory_mib:g} MiB 已释放，回收后服务剩余 "
                    f"{self.free_memory_mib():g} MiB，最终状态为配置回收拒绝。"
                )
                impact["affected_active_requests"].append(
                    {
                        "request_id": request.request_id,
                        "device_id": request.device_id,
                        "model_version": request.model_version,
                        "tile_count": request.tile_count,
                        "reserved_memory_mib": reservation.required_memory_mib,
                        "admitted_at_s": reservation.admitted_at_s,
                        "finish_time_s": reservation.finish_time_s,
                        "release_ledger_seq": ledger_entry["ledger_seq"],
                    }
                )
                impact["released_memory_mib"] += reservation.required_memory_mib
                self._wait_event(
                    now,
                    request.request_id,
                    "CONFIG_ACTIVE_RESERVATION_RECLAIMED",
                    {"event_id": event.event_id, "released_memory_mib": reservation.required_memory_mib},
                )
                self._emit_decision(
                    now=now,
                    request=request,
                    action="REJECT_CONFIG_ACTIVE",
                    reason_code="CONFIG_CHANGE_RESERVATION_RECLAIM",
                    required_mib=reservation.required_memory_mib,
                    extra={"config_event_id": event.event_id, "ledger_seq": ledger_entry["ledger_seq"]},
                )

            queue_matches = [
                entry
                for entry in self.queue
                if self._event_matches_config_scope(entry.request, event.device_id, event.affected_model_versions)
            ]
            queue_matches.sort(key=lambda entry: (entry.enqueue_sequence, entry.request.request_id))
            for entry in queue_matches:
                request = entry.request
                self.queue.remove(entry)
                result = self.results_by_id[request.request_id]
                result["final_state"] = "REJECTED_CONFIG_RECLAIM"
                result["timeout"] = {
                    "threshold_s": self.timeout_s,
                    "trigger": "配置变更事件在等待超时前回收该版本等待名额",
                    "waited_s_at_reclaim": now - entry.enqueued_at_s,
                    "category": "CONFIG_RECLAIMED",
                    "reason_code": "CONFIG_CHANGE_QUEUE_SLOT_RECLAIM",
                    "current_free_memory_mib": self.free_memory_mib(),
                    "required_memory_mib": entry.required_memory_mib,
                }
                result["config_change"] = {
                    "event_id": event.event_id,
                    "time_s": now,
                    "scope_device_id": event.device_id,
                    "affected_model_versions": event.affected_model_versions,
                    "released_memory_mib": 0.0,
                    "queue_slot_reclaimed": True,
                    "outcome": "QUEUE_SLOT_RECLAIMED",
                }
                result["decision_basis"].append(
                    f"配置变更 {event.event_id} 命中设备 {event.device_id or 'ALL'} 与模型 "
                    f"{', '.join(event.affected_model_versions)}；该请求的队列等待名额被回收，"
                    "不计显存释放，最终按配置变更回收归因。"
                )
                self._append_ledger(
                    now=now,
                    operation="QUEUE_SLOT_RECLAIM",
                    model_version=request.model_version,
                    request_id=request.request_id,
                    config_event_id=event.event_id,
                    amount_mib=0.0,
                    reason=f"配置变更 {event.event_id} 回收队列等待名额",
                )
                impact["reclaimed_queue_requests"].append(
                    {
                        "request_id": request.request_id,
                        "device_id": request.device_id,
                        "model_version": request.model_version,
                        "tile_count": request.tile_count,
                        "required_memory_mib": entry.required_memory_mib,
                        "enqueued_at_s": entry.enqueued_at_s,
                        "waited_s_at_reclaim": now - entry.enqueued_at_s,
                    }
                )
                impact["queue_slots_reclaimed"] += 1
                self._wait_event(
                    now,
                    request.request_id,
                    "CONFIG_QUEUE_SLOT_RECLAIMED",
                    {"event_id": event.event_id},
                )
                self._emit_decision(
                    now=now,
                    request=request,
                    action="REJECT_CONFIG_QUEUE",
                    reason_code="CONFIG_CHANGE_QUEUE_SLOT_RECLAIM",
                    required_mib=entry.required_memory_mib,
                    extra={"config_event_id": event.event_id},
                )

            after_total = self.total_reserved_mib()
            impact["ledger_after_total_mib"] = after_total
            impact["free_after_mib"] = self.capacity - after_total
            impact["reconciliation"] = {
                "before_total_minus_released_matches_after": abs(
                    before_total - impact["released_memory_mib"] - after_total
                )
                <= EPS,
                "model_sum_matches_global": abs(sum(self.model_balances.values()) - after_total) <= EPS,
                "all_model_balances_nonnegative": all(balance >= -EPS for balance in self.model_balances.values()),
                "global_within_capacity": after_total <= self.capacity + EPS,
            }
            impact["reconciled"] = all(impact["reconciliation"].values())
            self.config_impacts.append(impact)

    def _queue_rank_key(self, entry: QueueEntry, now: int) -> tuple[int, int, int]:
        waited = now - entry.enqueued_at_s
        return (-entry.request.priority, -waited, entry.enqueue_sequence)

    def _process_timeouts(self, now: int) -> None:
        for entry in list(self.queue):
            waited = now - entry.enqueued_at_s
            if waited < self.timeout_s:
                continue
            self.queue.remove(entry)
            request = entry.request
            required = entry.required_memory_mib
            free_now = self.free_memory_mib()

            if free_now + EPS >= required:
                category = "THRESHOLD_TOO_STRICT"
                reason_code = "QUEUE_TIMEOUT_THRESHOLD_POLICY"
                basis = [
                    f"请求已等待 {waited}s，达到阈值 queue_timeout_s={self.timeout_s}s，触发条件为 waited_s >= threshold",
                    f"超时裁决时刻剩余显存 {free_now:g} MiB，已可容纳需求 {required:g} MiB",
                    "超时检查先于队列调度执行，因此该拒绝归因于等待阈值过严；可延长阈值或启用降级。",
                ]
            else:
                category = "CAPACITY_INSUFFICIENT"
                reason_code = "QUEUE_TIMEOUT_CAPACITY"
                basis = [
                    f"请求已等待 {waited}s，达到阈值 queue_timeout_s={self.timeout_s}s，触发条件为 waited_s >= threshold",
                    f"超时时刻剩余显存 {free_now:g} MiB 仍小于需求 {required:g} MiB",
                    "等待期间未获得足够释放，根因归类为容量不足；应扩容显存、增加副本或降低瓦片/降级。",
                ]

            suggestion = self._degradation_suggestion(request, required)
            result = self.results_by_id[request.request_id]
            result["final_state"] = "REJECTED_TIMEOUT"
            result["decision_reason_code"] = reason_code
            result["decision_basis"].extend(basis)
            result["timeout"] = {
                "threshold_s": self.timeout_s,
                "trigger_condition": f"waited_s({waited}) >= queue_timeout_s({self.timeout_s})",
                "waited_s": waited,
                "timed_out_at_s": now,
                "category": category,
                "reason_code": reason_code,
                "current_free_memory_mib": free_now,
                "required_memory_mib": required,
            }
            if suggestion is not None:
                result["degradation_suggestion"] = suggestion
            if result.get("queue") is not None:
                result["queue"]["exited_at_s"] = now
                result["queue"]["exit_reason"] = category
            self._wait_event(
                now,
                request.request_id,
                "QUEUE_TIMEOUT",
                {"category": category, "waited_s": waited, "threshold_s": self.timeout_s},
            )
            self._emit_decision(
                now=now,
                request=request,
                action="REJECT_TIMEOUT",
                reason_code=reason_code,
                required_mib=required,
                extra={"timeout_category": category, "waited_s": waited, "threshold_s": self.timeout_s},
            )

    def _dispatch_queue(self, now: int) -> None:
        if not self.queue:
            return
        ranked = sorted(self.queue, key=lambda entry: self._queue_rank_key(entry, now))
        rank_by_id = {entry.request.request_id: index + 1 for index, entry in enumerate(ranked)}
        for entry in ranked:
            if entry not in self.queue:
                continue
            request = entry.request
            required = entry.required_memory_mib
            free_now = self.free_memory_mib()
            if required > free_now + EPS:
                continue

            self.queue.remove(entry)
            spec = self.models[request.model_version]
            duration = request.duration_s or spec.default_duration_s(request.tile_count)
            finish_time = now + duration
            reservation = ActiveReservation(
                request=request,
                required_memory_mib=required,
                admitted_at_s=now,
                finish_time_s=finish_time,
                admission_order=self.arrival_order_by_id[request.request_id],
            )
            self.active[request.request_id] = reservation
            ledger_entry = self._append_ledger(
                now=now,
                operation="RESERVE",
                model_version=request.model_version,
                request_id=request.request_id,
                amount_mib=required,
                reason=f"按队列顺序第 {rank_by_id[request.request_id]} 位调度准入",
            )
            waited = now - entry.enqueued_at_s
            result = self.results_by_id[request.request_id]
            result["initial_decision"] = "QUEUE"
            result["final_state"] = "IN_FLIGHT"
            result["decision_reason_code"] = "QUEUE_DISPATCH_ADMIT"
            result["admitted_at_s"] = now
            result["promoted_at_s"] = now
            result["reserved_memory_mib"] = required
            result["reserve_ledger_seq"] = ledger_entry["ledger_seq"]
            result["decision_basis"].append(
                f"显存释放后队列调度：排队位次 {rank_by_id[request.request_id]}，已等待 {waited}s；"
                f"剩余 {free_now:g} MiB >= 需求 {required:g} MiB，提升为准入并预留。"
            )
            if result.get("queue") is not None:
                result["queue"].update(
                    {
                        "promoted_at_s": now,
                        "waited_before_promotion_s": waited,
                        "queue_rank_at_dispatch": rank_by_id[request.request_id],
                        "exited_at_s": now,
                        "exit_reason": "PROMOTED",
                    }
                )
            self._wait_event(
                now,
                request.request_id,
                "QUEUE_PROMOTED",
                {"waited_s": waited, "queue_rank": rank_by_id[request.request_id], "reserved_memory_mib": required},
            )
            self._emit_decision(
                now=now,
                request=request,
                action="PROMOTE_QUEUE",
                reason_code="QUEUE_DISPATCH_ADMIT",
                required_mib=required,
                extra={
                    "waited_s": waited,
                    "queue_rank": rank_by_id[request.request_id],
                    "ledger_seq": ledger_entry["ledger_seq"],
                },
            )

    def _process_arrivals(self, now: int) -> None:
        group = [request for request in self.scenario.requests if request.arrival_time_s == now]
        for request in group:
            result = self._build_result(request)
            self.results_by_id[request.request_id] = result
            self.request_results.append(result)

            spec = self.models[request.model_version]
            required = spec.estimate_memory_mib(request.tile_count)
            free_before = float(result["free_memory_before_decision_mib"])
            total_before = self.capacity - free_before
            basis = [
                f"模型声明 {request.model_version}: base={spec.base_memory_mib:g} MiB, "
                f"tile_scale={spec.tile_scale_mib_per_tile:g} MiB/瓦片",
                f"单请求显存估算 = {spec.base_memory_mib:g} + {request.tile_count} × "
                f"{spec.tile_scale_mib_per_tile:g} = {required:g} MiB",
                f"比对前全局预留 {total_before:g} MiB、上限 {self.capacity:g} MiB、剩余 {free_before:g} MiB",
                f"同刻到达编号 arrival_order={result['arrival_order']}，same_time_order={result['same_time_order']}",
                f"排队比较规则：{self.scenario.queue_order_rule}",
            ]
            result["decision_basis"] = basis

            if required > self.capacity + EPS:
                result["initial_decision"] = "REJECT"
                result["decision_reason_code"] = "REJECT_REQUEST_EXCEEDS_SERVICE_CAPACITY"
                result["final_state"] = "REJECTED_OVERSIZED"
                result["decision_basis"].append(
                    f"结论：拒绝。估算需求 {required:g} MiB 超过服务显存上限 {self.capacity:g} MiB，"
                    "即使账本清空也无法满足。"
                )
                self._emit_decision(
                    now=now,
                    request=request,
                    action="REJECT_OVERSIZED",
                    reason_code="REJECT_REQUEST_EXCEEDS_SERVICE_CAPACITY",
                    required_mib=required,
                )
                continue

            if required <= free_before + EPS:
                duration = request.duration_s or spec.default_duration_s(request.tile_count)
                finish_time = now + duration
                reservation = ActiveReservation(
                    request=request,
                    required_memory_mib=required,
                    admitted_at_s=now,
                    finish_time_s=finish_time,
                    admission_order=result["arrival_order"],
                )
                self.active[request.request_id] = reservation
                ledger_entry = self._append_ledger(
                    now=now,
                    operation="RESERVE",
                    model_version=request.model_version,
                    request_id=request.request_id,
                    amount_mib=required,
                    reason="到达时剩余显存充足，准入并记录逐版本预留",
                )
                result["initial_decision"] = "ADMIT"
                result["decision_reason_code"] = "ADMIT_SUFFICIENT_FREE_MEMORY"
                result["final_state"] = "IN_FLIGHT"
                result["admitted_at_s"] = now
                result["reserved_memory_mib"] = required
                result["reserve_ledger_seq"] = ledger_entry["ledger_seq"]
                result["decision_basis"].append(
                    f"结论：准入。{required:g} MiB <= 当前剩余 {free_before:g} MiB；"
                    f"预计逻辑完成时刻 {finish_time}s，完成时释放预留。"
                )
                self._emit_decision(
                    now=now,
                    request=request,
                    action="ADMIT_ARRIVAL",
                    reason_code="ADMIT_SUFFICIENT_FREE_MEMORY",
                    required_mib=required,
                    extra={"finish_time_s": finish_time, "ledger_seq": ledger_entry["ledger_seq"]},
                )
            else:
                self.queue_sequence += 1
                entry = QueueEntry(
                    request=request,
                    required_memory_mib=required,
                    enqueued_at_s=now,
                    enqueue_sequence=self.queue_sequence,
                )
                self.queue.append(entry)
                result["initial_decision"] = "QUEUE"
                result["decision_reason_code"] = "QUEUE_INSUFFICIENT_FREE_MEMORY"
                result["final_state"] = "QUEUED"
                result["queue"] = {
                    "enqueued_at_s": now,
                    "enqueue_sequence": self.queue_sequence,
                    "timeout_threshold_s": self.timeout_s,
                    "timeout_trigger_condition": f"waited_s >= {self.timeout_s}",
                }
                result["decision_basis"].append(
                    f"结论：排队。需求 {required:g} MiB > 当前剩余 {free_before:g} MiB，"
                    f"但未超过总上限 {self.capacity:g} MiB；将按优先级、等待时长和到达序号排序。"
                )
                self._wait_event(
                    now,
                    request.request_id,
                    "QUEUE_ENQUEUED",
                    {"required_memory_mib": required, "enqueue_sequence": self.queue_sequence},
                )
                self._emit_decision(
                    now=now,
                    request=request,
                    action="QUEUE_ARRIVAL",
                    reason_code="QUEUE_INSUFFICIENT_FREE_MEMORY",
                    required_mib=required,
                    extra={"enqueue_sequence": self.queue_sequence, "free_before_mib": free_before},
                )

    def _record_tick(self, now: int) -> None:
        ranked = sorted(self.queue, key=lambda entry: self._queue_rank_key(entry, now))
        queue_snapshot: list[dict[str, Any]] = []
        for rank, entry in enumerate(ranked, start=1):
            waited = now - entry.enqueued_at_s
            queue_snapshot.append(
                {
                    "queue_rank": rank,
                    "request_id": entry.request.request_id,
                    "device_id": entry.request.device_id,
                    "model_version": entry.request.model_version,
                    "tile_count": entry.request.tile_count,
                    "priority": entry.request.priority,
                    "required_memory_mib": entry.required_memory_mib,
                    "enqueued_at_s": entry.enqueued_at_s,
                    "observed_at_s": now,
                    "waited_s": waited,
                    "enqueue_sequence": entry.enqueue_sequence,
                    "order_key": {
                        "priority_desc": entry.request.priority,
                        "waited_s_desc": waited,
                        "enqueue_sequence_asc": entry.enqueue_sequence,
                    },
                }
            )
        active_snapshot = [
            {
                "request_id": reservation.request.request_id,
                "device_id": reservation.request.device_id,
                "model_version": reservation.request.model_version,
                "required_memory_mib": reservation.required_memory_mib,
                "admitted_at_s": reservation.admitted_at_s,
                "finish_time_s": reservation.finish_time_s,
            }
            for reservation in sorted(
                self.active.values(), key=lambda item: (item.admission_order, item.request.request_id)
            )
        ]
        total = self.total_reserved_mib()
        self.ticks.append(
            {
                "time_s": now,
                "model_reserved_mib": dict(self.model_balances),
                "global_reserved_mib": total,
                "service_capacity_mib": self.capacity,
                "global_free_mib": self.capacity - total,
                "active_request_ids": [item["request_id"] for item in active_snapshot],
                "active_reservations": active_snapshot,
                "queue_snapshot": queue_snapshot,
            }
        )

    def _finalize(self) -> None:
        for entry in self.queue:
            result = self.results_by_id[entry.request.request_id]
            if result["final_state"] == "QUEUED":
                result["final_state"] = "QUEUED_AT_END"
                if result.get("queue") is not None:
                    result["queue"]["still_waiting_at_end_s"] = self.scenario.end_time_s
        for reservation in self.active.values():
            result = self.results_by_id[reservation.request.request_id]
            if result["final_state"] == "IN_FLIGHT":
                result["final_state"] = "IN_FLIGHT_AT_END"

    def run(self) -> RunResult:
        for now in range(0, self.scenario.end_time_s + 1):
            self._process_completions(now)
            self._process_config_events(now)
            self._process_timeouts(now)
            self._dispatch_queue(now)
            self._process_arrivals(now)
            self._record_tick(now)
        self._finalize()

        trace = {
            "schema_version": "1.0",
            "engine": "haptic_map.engine.AdjudicationEngine",
            "seed": self.scenario.config.get("seed"),
            "memory_unit": MEMORY_UNIT,
            "service_capacity_mib": self.capacity,
            "queue_timeout_s": self.timeout_s,
            "queue_order_rule": self.scenario.queue_order_rule,
            "timeout_comparison": self.scenario.config.get("timeout_comparison", ">="),
            "logical_times": list(range(0, self.scenario.end_time_s + 1)),
            "event_pipeline_order": [
                "completions",
                "config_changes",
                "queue_timeouts",
                "queue_dispatch",
                "same_time_arrivals",
                "tick_snapshot",
            ],
            "decision_sequence": self.decision_events,
            "ledger": self.ledger_entries,
            "ticks": self.ticks,
            "queue_wait_events": self.wait_events,
            "config_impacts": self.config_impacts,
            "peak_global_reserved_mib": self.peak_global_mib,
            "peak_global_time_s": self.peak_time_s,
            "model_peak_reserved_mib": dict(self.model_peaks_mib),
            "model_peak_time_s": dict(self.model_peak_times_s),
            "final_model_balances_mib": dict(self.model_balances),
            "final_total_reserved_mib": self.total_reserved_mib(),
        }
        return RunResult(
            scenario=self.scenario,
            trace=trace,
            request_results=self.request_results,
        )


def run_scenario(scenario_dir: str | Path) -> RunResult:
    scenario = load_scenario(scenario_dir)
    engine = AdjudicationEngine(scenario)
    return engine.run()
