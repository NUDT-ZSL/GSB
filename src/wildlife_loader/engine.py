from __future__ import annotations

from typing import Any

from .canonical import byte_sum, fingerprint
from .ledger import MemoryLedger
from .model import CaseInput, BatchRequest, Shard
from .validation import topological_order

INCIDENT_LOAD_FAILURE = 3001
INCIDENT_VERIFY_FAILURE = 3002
INCIDENT_MEMORY_BLOCK = 3101
INCIDENT_PUBLISH_BLOCKED = 3102
INCIDENT_DEADLINE_EXCEEDED = 3201

BUSINESS_STATUS_CODE = {
    "SWITCHED": 0,
    "RECOVERED_SWITCHED": 0,
    "BLOCKED_MEMORY": 2101,
    "PUBLISH_BLOCKED_SHADOW_READY": 2102,
    "ROLLED_BACK_OLD_PARTIAL": 2103,
    "ABANDONED_SWITCH_NO_SHADOW": 2104,
}


class SimulationError(RuntimeError):
    pass


class Simulation:
    def __init__(self, case: CaseInput, recover_after_failure: bool = False):
        self.case = case
        self.recover_after_failure = recover_after_failure
        self.lease = case.lease
        self.shard_map = case.shard_map()
        self.planned_order = topological_order(case.shards)
        self.new_version_id = case.new_version_id
        self.pointer_version_id = self.lease.old_version_id

        self.ledger = MemoryLedger(
            capacity_bytes=self.lease.capacity_bytes,
            old_version_bytes=self.lease.old_version_bytes,
            accounting_scope=self.lease.accounting_scope,
        )
        if self.lease.preexisting_transient_bytes > 0:
            self.ledger.reserve(
                "transient_cache",
                self.lease.preexisting_transient_bytes,
                "transient_reservation",
                0,
            )

        ordered_requests = sorted(
            case.requests,
            key=lambda request: (request.arrival_time, request.batch_id),
        )
        self.request_states: list[dict[str, Any]] = [
            {
                "request": request,
                "arrived": False,
                "status": "future",
                "assigned_version_id": None,
                "start_time": None,
                "finish_time": None,
                "duration_ticks": None,
                "pinned_version_id": None,
                "deadline_met": None,
                "warning": False,
            }
            for request in ordered_requests
        ]
        self.shard_states: dict[str, dict[str, Any]] = {
            shard.shard_id: {
                "shard": shard,
                "status": "pending",
                "attempt": 0,
                "start_time": None,
                "finish_time": None,
                "duration_ticks": None,
                "history": [],
                "failure_kind": None,
            }
            for shard in case.shards
        }

        self.time = 0
        self.arrival_cursor = 0
        self.release_cursor = 0
        self.active_batch: dict[str, Any] | None = None
        self.active_load: dict[str, Any] | None = None

        self.timeline: list[dict[str, Any]] = []
        self.incidents: list[dict[str, Any]] = []
        self.block_points: list[dict[str, Any]] = []
        self.rollback_records: list[dict[str, Any]] = []
        self.version_events: list[dict[str, Any]] = []
        self.warnings: list[dict[str, Any]] = []
        self.recovery_plan: dict[str, Any] | None = None

        self.publish_done = False
        self.publish_block: dict[str, Any] | None = None
        self.loader_aborted = False
        self.recovery_used = False
        self.injection_consumed = False
        self.blocked_shard_id: str | None = None
        self.active_block: dict[str, Any] | None = None
        self.load_sequence = 0
        self.event_seq = 0
        self.iterations = 0
        self.status: str | None = None

        injection = case.injection or {}
        self.injection_type = injection.get("type") if isinstance(injection, dict) else None
        configured_target = injection.get("fail_shard_id") if isinstance(injection, dict) else None
        if self.injection_type in ("load-failure", "verify-failure"):
            if configured_target:
                self.failure_target = str(configured_target)
            else:
                self.failure_target = self.planned_order[min(3, len(self.planned_order) - 1)]
        else:
            self.failure_target = None

    def run(self) -> dict[str, Any]:
        while True:
            self.iterations += 1
            if self.iterations > 200000:
                raise SimulationError("logical simulation exceeded deterministic iteration guard")

            moment_events: list[dict[str, Any]] = []
            next_times: list[int] = []
            if self.arrival_cursor < len(self.request_states):
                next_times.append(self.request_states[self.arrival_cursor]["request"].arrival_time)
            if self.active_batch is not None:
                next_times.append(int(self.active_batch["finish_time"]))
            if self.active_load is not None:
                next_times.append(int(self.active_load["finish_time"]))
            if self.release_cursor < len(self.lease.release_events):
                next_times.append(self.lease.release_events[self.release_cursor].time)

            self.time = min(next_times) if next_times else self.time
            current_time = self.time

            self._process_release_events(current_time, moment_events)
            if self.active_load is not None and int(self.active_load["finish_time"]) == current_time:
                self._complete_load(current_time, moment_events)
            if self.active_batch is not None and int(self.active_batch["finish_time"]) == current_time:
                self._complete_batch(current_time, moment_events)
            self._admit_arrivals(current_time, moment_events)

            if not self.publish_done and self.publish_block is None and self._all_shards_ready():
                self._try_publish(current_time, moment_events)

            if self.active_batch is None:
                self._schedule_batch(current_time, moment_events)
            if self.active_load is None and not self.loader_aborted and not self.publish_done:
                self._schedule_load(current_time, moment_events)

            self.ledger.snapshot(current_time, self.pointer_version_id, moment_events)
            self._record_moment(moment_events)

            if self._all_batches_completed() and self.active_batch is None and self.active_load is None:
                if self.publish_done:
                    self.status = "RECOVERED_SWITCHED" if self.recovery_used else "SWITCHED"
                    break
                if self.loader_aborted:
                    self.status = self._rollback_status()
                    break
                if self.publish_block is not None:
                    self.status = "PUBLISH_BLOCKED_SHADOW_READY"
                    break
                if self.blocked_shard_id is not None:
                    self.status = "BLOCKED_MEMORY"
                    break
                if self._all_shards_ready():
                    self.status = "BLOCKED_MEMORY"
                    break

        return self._build_result()

    # ------------------------------------------------------------------ events

    def _record(self, time: int, event_type: str, moment: list[dict[str, Any]], **data: Any) -> dict[str, Any]:
        self.event_seq += 1
        event = {"seq": self.event_seq, "time": time, "event_type": event_type, **data}
        self.timeline.append(event)
        moment.append({"seq": event["seq"], "event_type": event_type, "time": time})
        return event

    def _record_moment(self, moment: list[dict[str, Any]]) -> None:
        if not moment:
            return
        # Snapshot already receives the compact moment markers; timeline is authoritative.
        return

    def _process_release_events(self, current_time: int, moment: list[dict[str, Any]]) -> None:
        while (
            self.release_cursor < len(self.lease.release_events)
            and self.lease.release_events[self.release_cursor].time == current_time
        ):
            event = self.lease.release_events[self.release_cursor]
            released = self.ledger.release_amount("transient_cache", event.bytes, current_time)
            self._record(
                current_time,
                "MEMORY_RELEASE",
                moment,
                bytes=event.bytes,
                released_bytes=released,
                reason=event.reason,
            )
            self.release_cursor += 1

    def _admit_arrivals(self, current_time: int, moment: list[dict[str, Any]]) -> None:
        while self.arrival_cursor < len(self.request_states):
            state = self.request_states[self.arrival_cursor]
            request: BatchRequest = state["request"]
            if request.arrival_time != current_time:
                break
            state["arrived"] = True
            state["status"] = "queued"
            state["assigned_version_id"] = (
                self.new_version_id if self.pointer_version_id == self.new_version_id else self.lease.old_version_id
            )
            self._record(
                current_time,
                "BATCH_ARRIVED",
                moment,
                batch_id=request.batch_id,
                arrival_time=request.arrival_time,
                max_latency_ticks=request.max_latency_ticks,
                assigned_version_id=state["assigned_version_id"],
            )
            self.arrival_cursor += 1

    # ------------------------------------------------------------------ batches

    def _batch_duration(self, request: BatchRequest) -> int:
        return max(1, (request.photo_count + self.lease.inference_photos_per_tick - 1) // self.lease.inference_photos_per_tick)

    def _schedule_batch(self, current_time: int, moment: list[dict[str, Any]]) -> None:
        candidates = [
            state
            for state in self.request_states
            if state["arrived"] and state["status"] == "queued"
        ]
        if not candidates:
            return
        candidates.sort(
            key=lambda state: (
                state["request"].arrival_time + state["request"].max_latency_ticks,
                state["request"].arrival_time,
                state["request"].batch_id,
            )
        )
        state = candidates[0]
        request: BatchRequest = state["request"]
        if not self.ledger.reserve(
            owner=f"batch:{request.batch_id}",
            amount=request.workspace_bytes,
            kind="inference_workspace",
            time=current_time,
            batch_id=request.batch_id,
        ):
            incident = {
                "code": INCIDENT_MEMORY_BLOCK,
                "type": "INFERENCE_WORKSPACE_BLOCKED",
                "time": current_time,
                "batch_id": request.batch_id,
                "required_bytes": request.workspace_bytes,
                "current_free_bytes": self.ledger.free_bytes,
                "message": "批处理推理工作区无法预留，请求保持排队",
            }
            self.incidents.append(incident)
            self._record(
                current_time,
                "BATCH_MEMORY_BLOCKED",
                moment,
                **{k: v for k, v in incident.items() if k not in ("code", "time")},
            )
            return

        duration = self._batch_duration(request)
        state["status"] = "running"
        state["start_time"] = current_time
        state["duration_ticks"] = duration
        state["finish_time"] = current_time + duration
        state["pinned_version_id"] = state["assigned_version_id"]
        self.active_batch = state
        self._record(
            current_time,
            "BATCH_STARTED",
            moment,
            batch_id=request.batch_id,
            version_id=state["pinned_version_id"],
            start_time=current_time,
            finish_time=state["finish_time"],
            duration_ticks=duration,
            workspace_bytes=request.workspace_bytes,
        )

    def _complete_batch(self, current_time: int, moment: list[dict[str, Any]]) -> None:
        state = self.active_batch
        if state is None:
            return
        request: BatchRequest = state["request"]
        self.ledger.release(f"batch:{request.batch_id}", current_time)
        latency = current_time - request.arrival_time
        deadline = request.arrival_time + request.max_latency_ticks
        met = latency <= request.max_latency_ticks
        state["status"] = "completed"
        state["finish_time"] = current_time
        state["deadline_met"] = met
        state["warning"] = not met
        self.active_batch = None
        self._record(
            current_time,
            "BATCH_COMPLETED",
            moment,
            batch_id=request.batch_id,
            version_id=state["pinned_version_id"],
            start_time=state["start_time"],
            finish_time=current_time,
            latency_ticks=latency,
            deadline_time=deadline,
            deadline_met=met,
        )
        if not met:
            warning = {
                "code": INCIDENT_DEADLINE_EXCEEDED,
                "type": "BATCH_STARVATION_DEADLINE_EXCEEDED",
                "time": current_time,
                "batch_id": request.batch_id,
                "arrival_time": request.arrival_time,
                "start_time": state["start_time"],
                "finish_time": current_time,
                "latency_ticks": latency,
                "max_latency_ticks": request.max_latency_ticks,
                "deadline_time": deadline,
                "used_version_id": state["pinned_version_id"],
                "message": f"批号 {request.batch_id} 延迟 {latency} tick，超过上限 {request.max_latency_ticks}",
            }
            self.warnings.append(warning)
            self.incidents.append(dict(warning))
            self._record(current_time, "BATCH_DEADLINE_WARNING", moment, batch_id=request.batch_id, latency_ticks=latency)

    # ------------------------------------------------------------------ shards

    def _shard_duration(self, shard: Shard) -> int:
        rate = self.lease.load_bytes_per_tick
        return max(1, (shard.size_bytes + rate - 1) // rate)

    def _all_shards_ready(self) -> bool:
        return all(state["status"] == "ready" for state in self.shard_states.values())

    def _ready_dependency_ids(self, shard: Shard) -> bool:
        return all(self.shard_states[dep]["status"] == "ready" for dep in shard.dependencies if dep in self.shard_states)

    def _select_next_shard(self) -> dict[str, Any] | None:
        if self.blocked_shard_id is not None:
            blocked = self.shard_states.get(self.blocked_shard_id)
            if blocked is not None and blocked["status"] == "pending":
                return blocked
            self.blocked_shard_id = None
            self.active_block = None

        candidates = [
            state
            for state in self.shard_states.values()
            if state["status"] == "pending" and self._ready_dependency_ids(state["shard"])
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda state: (-state["shard"].size_bytes, state["shard"].shard_id))
        return candidates[0]

    def _schedule_load(self, current_time: int, moment: list[dict[str, Any]]) -> None:
        state = self._select_next_shard()
        if state is None:
            return
        shard: Shard = state["shard"]
        owner = f"shard:{shard.shard_id}"
        if not self.ledger.can_reserve(shard.size_bytes):
            self._record_memory_block(current_time, state, moment)
            return

        if not self.ledger.reserve(
            owner=owner,
            amount=shard.size_bytes,
            kind="shadow_shard",
            time=current_time,
            shard_id=shard.shard_id,
        ):
            self._record_memory_block(current_time, state, moment)
            return

        self.load_sequence += 1
        state["attempt"] += 1
        state["status"] = "loading"
        state["start_time"] = current_time
        duration = self._shard_duration(shard)
        state["duration_ticks"] = duration
        state["finish_time"] = current_time + duration
        state["history"].append(
            {
                "attempt": state["attempt"],
                "start_time": current_time,
                "finish_time": state["finish_time"],
                "status": "loading",
            }
        )
        self.active_load = state
        if self.active_block is not None and self.active_block.get("shard_id") == shard.shard_id:
            self.active_block["resumed_time"] = current_time
            self.active_block["status"] = "RESUMED"
            self._record(
                current_time,
                "SHARD_BLOCK_RESUMED",
                moment,
                shard_id=shard.shard_id,
                block_id=self.active_block.get("block_id"),
                reused_ready_shard_ids=self.ledger.active_shard_ids(),
            )
            self.active_block = None
            self.blocked_shard_id = None
        self._record(
            current_time,
            "SHARD_STARTED",
            moment,
            shard_id=shard.shard_id,
            sequence=self.load_sequence,
            planned_order_index=self.planned_order.index(shard.shard_id) + 1,
            attempt=state["attempt"],
            size_bytes=shard.size_bytes,
            tensor=shard.tensor,
            dependencies=list(shard.dependencies),
            start_time=current_time,
            finish_time=state["finish_time"],
            duration_ticks=duration,
        )

    def _record_memory_block(self, current_time: int, state: dict[str, Any], moment: list[dict[str, Any]]) -> None:
        shard: Shard = state["shard"]
        deficit = shard.size_bytes - self.ledger.free_bytes
        if self.active_block is not None and self.active_block.get("shard_id") == shard.shard_id:
            block = self.active_block
            block["last_observed_time"] = current_time
            block["attempts"] += 1
            block["current_free_bytes"] = self.ledger.free_bytes
            block["used_bytes"] = self.ledger.used_bytes
            block["deficit_bytes"] = max(0, deficit)
        else:
            block = {
                "block_id": f"BLOCK-{len(self.block_points) + 1:03d}",
                "kind": "SHARD_MEMORY_INSUFFICIENT",
                "time": current_time,
                "first_time": current_time,
                "last_observed_time": current_time,
                "shard_id": shard.shard_id,
                "tensor": shard.tensor,
                "required_bytes": shard.size_bytes,
                "capacity_bytes": self.ledger.capacity_bytes,
                "used_bytes": self.ledger.used_bytes,
                "current_free_bytes": self.ledger.free_bytes,
                "deficit_bytes": max(0, deficit),
                "attempts": 1,
                "status": "WAITING_RELEASE",
                "resume_policy": "保留该阻断分片与全部已就绪分片；余量释放后从同一分片继续，不重装就绪分片",
            }
            self.block_points.append(block)
            self.active_block = block
        self.blocked_shard_id = shard.shard_id
        incident = {
            "code": INCIDENT_MEMORY_BLOCK,
            "type": "SHARD_MEMORY_BLOCK",
            "time": current_time,
            "block_id": block["block_id"],
            "shard_id": shard.shard_id,
            "required_bytes": shard.size_bytes,
            "current_free_bytes": self.ledger.free_bytes,
            "deficit_bytes": max(0, deficit),
            "message": (
                f"下一片 {shard.shard_id} 需要 {shard.size_bytes} 字节，"
                f"当前余量 {self.ledger.free_bytes} 字节，缺口 {max(0, deficit)} 字节；暂停该片并等待释放"
            ),
        }
        self.incidents.append(incident)
        self._record(
            current_time,
            "MEMORY_BLOCKED",
            moment,
            block_id=block["block_id"],
            shard_id=shard.shard_id,
            required_bytes=shard.size_bytes,
            current_free_bytes=self.ledger.free_bytes,
            deficit_bytes=max(0, deficit),
        )

    def _complete_load(self, current_time: int, moment: list[dict[str, Any]]) -> None:
        state = self.active_load
        if state is None:
            return
        shard: Shard = state["shard"]
        state["finish_time"] = current_time
        state["history"][-1]["finish_time"] = current_time

        is_injected_target = (
            self.injection_type in ("load-failure", "verify-failure")
            and shard.shard_id == self.failure_target
            and not self.injection_consumed
        )
        if is_injected_target:
            self.injection_consumed = True
            if self.injection_type == "load-failure":
                state["status"] = "load_failed"
                state["failure_kind"] = "load_failure"
                state["history"][-1]["status"] = "load_failed"
                self.ledger.release(f"shard:{shard.shard_id}", current_time)
                incident = {
                    "code": INCIDENT_LOAD_FAILURE,
                    "type": "SHARD_LOAD_FAILURE",
                    "time": current_time,
                    "shard_id": shard.shard_id,
                    "attempt": state["attempt"],
                    "message": f"注入的分片装载失败: {shard.shard_id}",
                }
                self.incidents.append(incident)
                self._record(current_time, "SHARD_LOAD_FAILED", moment, shard_id=shard.shard_id, attempt=state["attempt"])
                self._handle_interruption(current_time, state, "load-failure", moment)
            else:
                state["status"] = "verify_failed"
                state["failure_kind"] = "preheat_verification_failed"
                state["history"][-1]["status"] = "verify_failed"
                self.ledger.release(f"shard:{shard.shard_id}", current_time)
                incident = {
                    "code": INCIDENT_VERIFY_FAILURE,
                    "type": "SHARD_PREHEAT_VERIFY_FAILED",
                    "time": current_time,
                    "shard_id": shard.shard_id,
                    "attempt": state["attempt"],
                    "message": f"注入的分片预热校验未通过: {shard.shard_id}",
                }
                self.incidents.append(incident)
                self._record(current_time, "SHARD_VERIFY_FAILED", moment, shard_id=shard.shard_id, attempt=state["attempt"])
                self._handle_interruption(current_time, state, "verify-failure", moment)
        else:
            state["status"] = "ready"
            state["failure_kind"] = None
            state["history"][-1]["status"] = "ready"
            self._record(
                current_time,
                "SHARD_READY",
                moment,
                shard_id=shard.shard_id,
                attempt=state["attempt"],
                start_time=state["start_time"],
                finish_time=current_time,
                size_bytes=shard.size_bytes,
            )
        self.active_load = None

    def _handle_interruption(
        self,
        current_time: int,
        failed_state: dict[str, Any],
        reason: str,
        moment: list[dict[str, Any]],
    ) -> None:
        failed_id = failed_state["shard"].shard_id
        ready_ids = sorted(sid for sid, state in self.shard_states.items() if state["status"] == "ready")
        ready_bytes = byte_sum(self.shard_states[sid]["shard"].size_bytes for sid in ready_ids)
        descendants = self._descendants(failed_id)
        rollback = {
            "rollback_id": f"RB-{len(self.rollback_records) + 1:03d}",
            "time": current_time,
            "reason": reason,
            "active_version_before": self.pointer_version_id,
            "active_version_after": self.lease.old_version_id,
            "pointer_changed": False,
            "fallback_point": {
                "type": "old_version_plus_ready_shadow",
                "old_version_id": self.lease.old_version_id,
                "ready_shard_ids": ready_ids,
                "ready_shard_bytes": ready_bytes,
            },
            "invalidated_shard_ids": [failed_id],
            "affected_dependent_shard_ids": sorted(descendants),
            "service_version": self.lease.old_version_id,
            "message": (
                "未发生原子指针替换；所有已到达/在途请求继续归属旧版本"
                if ready_ids
                else "没有任何可用影子分片；放弃新版切换，旧版本保持完全可用"
            ),
        }
        self.rollback_records.append(rollback)
        self._record(
            current_time,
            "ROLLBACK_TO_OLD",
            moment,
            rollback_id=rollback["rollback_id"],
            ready_shard_ids=ready_ids,
            invalidated_shard_ids=[failed_id],
            pointer_version_id=self.pointer_version_id,
        )
        self.recovery_plan = self._build_recovery_plan(ready_ids, [failed_id])

        if self.recover_after_failure:
            failed_state["status"] = "pending"
            failed_state["failure_kind"] = None
            self.recovery_used = True
            self.loader_aborted = False
            self._record(
                current_time,
                "RECOVERY_REPLAN_ACTIVATED",
                moment,
                rollback_id=rollback["rollback_id"],
                replan_order=self.recovery_plan["replan_order"],
                preserved_ready_shard_ids=ready_ids,
            )
        else:
            self.loader_aborted = True

    def _descendants(self, root_id: str) -> set[str]:
        dependents: dict[str, list[str]] = {sid: [] for sid in self.shard_states}
        for shard in self.case.shards:
            for dep in shard.dependencies:
                if dep in dependents:
                    dependents[dep].append(shard.shard_id)
        seen: set[str] = set()
        stack = list(dependents.get(root_id, []))
        while stack:
            sid = stack.pop()
            if sid in seen:
                continue
            seen.add(sid)
            stack.extend(dependents.get(sid, []))
        return seen

    def _build_recovery_plan(self, ready_ids: list[str], invalidated_ids: list[str]) -> dict[str, Any]:
        ready_set = set(ready_ids)
        remaining = [sid for sid, state in self.shard_states.items() if state["status"] != "ready"]
        resolved = set(ready_set)
        replan_order: list[str] = []
        while remaining:
            eligible = [
                sid
                for sid in remaining
                if all(dep in resolved for dep in self.shard_states[sid]["shard"].dependencies)
            ]
            if not eligible:
                raise SimulationError("recovery plan cannot find eligible shard despite valid DAG")
            eligible.sort(key=lambda sid: (-self.shard_states[sid]["shard"].size_bytes, sid))
            chosen = eligible[0]
            replan_order.append(chosen)
            resolved.add(chosen)
            remaining.remove(chosen)

        return {
            "status": "PLANNED" if not self.recover_after_failure else "EXECUTING",
            "preserved_ready_shard_ids": sorted(ready_ids),
            "reused_ready_shard_ids": sorted(ready_ids),
            "invalidated_shard_ids": sorted(invalidated_ids),
            "replan_order": replan_order,
            "no_reload_ready_shards": True,
            "actions": [
                {"action": "KEEP_READY", "shard_id": sid, "reason": "已就绪且未失效，不重复装载"}
                for sid in sorted(ready_ids)
            ]
            + [
                {
                    "action": "LOAD_OR_REPLACE_SHARD",
                    "shard_id": sid,
                    "reason": "替换失效分片或装载剩余分片",
                    "dependencies": list(self.shard_states[sid]["shard"].dependencies),
                }
                for sid in replan_order
            ],
        }

    # ------------------------------------------------------------------ publish

    def _try_publish(self, current_time: int, moment: list[dict[str, Any]]) -> None:
        all_ids = [shard.shard_id for shard in self.case.shards]
        new_total = byte_sum(self.shard_states[sid]["shard"].size_bytes for sid in all_ids)
        coexistence_bytes = self.lease.old_version_bytes + new_total

        if self.lease.accounting_scope == "shadow_lease":
            if coexistence_bytes <= self.ledger.capacity_bytes:
                self._publish_pointer(current_time, coexistence_bytes, new_total, moment)
                return
            self.publish_block = {
                "kind": "ATOMIC_PUBLISH_COEXISTENCE_BLOCKED",
                "time": current_time,
                "required_coexistence_bytes": coexistence_bytes,
                "lease_capacity_bytes": self.ledger.capacity_bytes,
                "old_version_bytes": self.lease.old_version_bytes,
                "shadow_total_bytes": new_total,
                "shadow_used_bytes": self.ledger.used_bytes,
                "shortfall_bytes": coexistence_bytes - self.ledger.capacity_bytes,
                "ready_shard_ids": sorted(all_ids),
                "pointer_changed": False,
                "message": "影子副本全部分片已预热，但租约不足以授予新旧版本并存窗口；禁止部分发布指针",
            }
            self.block_points.append(self.publish_block)
            incident = {
                "code": INCIDENT_PUBLISH_BLOCKED,
                "type": "PUBLISH_COEXISTENCE_BLOCKED",
                "time": current_time,
                "required_coexistence_bytes": coexistence_bytes,
                "lease_capacity_bytes": self.ledger.capacity_bytes,
                "shortfall_bytes": self.publish_block["shortfall_bytes"],
                "message": self.publish_block["message"],
            }
            self.incidents.append(incident)
            self._record(
                current_time,
                "PUBLISH_BLOCKED",
                moment,
                **{k: v for k, v in incident.items() if k not in ("code", "time")},
            )
            return

        if coexistence_bytes > self.ledger.capacity_bytes or self.ledger.used_bytes > self.ledger.capacity_bytes:
            self.publish_block = {
                "kind": "ATOMIC_PUBLISH_MEMORY_INSUFFICIENT",
                "time": current_time,
                "required_coexistence_bytes": coexistence_bytes,
                "capacity_bytes": self.ledger.capacity_bytes,
                "used_bytes": self.ledger.used_bytes,
                "shortfall_bytes": max(0, coexistence_bytes - self.ledger.capacity_bytes),
                "ready_shard_ids": sorted(all_ids),
                "pointer_changed": False,
            }
            self.block_points.append(self.publish_block)
            self.incidents.append(
                {
                    "code": INCIDENT_PUBLISH_BLOCKED,
                    "type": "PUBLISH_MEMORY_BLOCK",
                    "time": current_time,
                    "message": "整套分片就绪但并存窗口核算失败；指针保持旧版本",
                }
            )
            self._record(current_time, "PUBLISH_BLOCKED", moment)
            return

        self._publish_pointer(current_time, coexistence_bytes, new_total, moment)

    def _publish_pointer(
        self,
        current_time: int,
        coexistence_bytes: int,
        new_total: int,
        moment: list[dict[str, Any]],
    ) -> None:
        old_id = self.pointer_version_id
        self.pointer_version_id = self.new_version_id
        self.publish_done = True

        ordered_states = sorted(
            self.request_states,
            key=lambda state: (state["request"].arrival_time, state["request"].batch_id),
        )
        old_boundary = None
        new_boundary = None
        for state in ordered_states:
            arrival = state["request"].arrival_time
            if arrival <= current_time and old_boundary is None or (
                arrival <= current_time and (old_boundary is None or arrival >= old_boundary["arrival_time"])
            ):
                old_boundary = {
                    "batch_id": state["request"].batch_id,
                    "arrival_time": arrival,
                }
            if arrival > current_time and (new_boundary is None or arrival < new_boundary["arrival_time"]):
                new_boundary = {
                    "batch_id": state["request"].batch_id,
                    "arrival_time": arrival,
                }

        event = {
            "event_type": "POINTER_SWITCH",
            "time": current_time,
            "from_version_id": old_id,
            "to_version_id": self.new_version_id,
            "atomic": True,
            "coexistence_bytes": coexistence_bytes,
            "old_version_bytes": self.lease.old_version_bytes,
            "new_shadow_total_bytes": new_total,
            "resident_shard_ids": sorted(self.shard_states),
            "ledger_used_bytes": self.ledger.used_bytes,
            "ledger_peak_bytes": self.ledger.peak_bytes,
            "same_tick_arrival_rule": "arrival_time <= switch_time 在同一逻辑时刻先接纳请求再原子替换，因此归旧版本",
            "last_old_arrival_batch": old_boundary,
            "first_new_arrival_batch": new_boundary,
        }
        self.version_events.append(event)
        self._record(
            current_time,
            "POINTER_SWITCH",
            moment,
            from_version_id=old_id,
            to_version_id=self.new_version_id,
            atomic=True,
            coexistence_bytes=coexistence_bytes,
            last_old_arrival_batch=old_boundary,
            first_new_arrival_batch=new_boundary,
        )

    # ------------------------------------------------------------------ completion

    def _all_batches_completed(self) -> bool:
        return all(state["status"] == "completed" for state in self.request_states)

    def _rollback_status(self) -> str:
        if any(record["fallback_point"]["ready_shard_ids"] for record in self.rollback_records):
            return "ROLLED_BACK_OLD_PARTIAL"
        return "ABANDONED_SWITCH_NO_SHADOW"

    def _build_result(self) -> dict[str, Any]:
        batches = []
        for state in sorted(
            self.request_states,
            key=lambda item: (item["request"].arrival_time, item["request"].batch_id),
        ):
            request: BatchRequest = state["request"]
            batches.append(
                {
                    "batch_id": request.batch_id,
                    "arrival_time": request.arrival_time,
                    "deadline_time": request.arrival_time + request.max_latency_ticks,
                    "max_latency_ticks": request.max_latency_ticks,
                    "photo_count": request.photo_count,
                    "workspace_bytes": request.workspace_bytes,
                    "assigned_version_id": state["assigned_version_id"],
                    "used_version_id": state["pinned_version_id"],
                    "start_time": state["start_time"],
                    "finish_time": state["finish_time"],
                    "latency_ticks": (
                        None
                        if state["finish_time"] is None or state["start_time"] is None
                        else state["finish_time"] - request.arrival_time
                    ),
                    "inference_duration_ticks": state["duration_ticks"],
                    "deadline_met": state["deadline_met"],
                    "starvation_warning": bool(state["warning"]),
                    "version_attribution_count": 1 if state["pinned_version_id"] else 0,
                }
            )

        shard_records = []
        for index, shard in enumerate(self.case.shards):
            state = self.shard_states[shard.shard_id]
            shard_records.append(
                {
                    "shard_id": shard.shard_id,
                    "tensor": shard.tensor,
                    "version_id": shard.version_id,
                    "size_bytes": shard.size_bytes,
                    "dependencies": list(shard.dependencies),
                    "planned_topological_order": self.planned_order.index(shard.shard_id) + 1,
                    "status": state["status"],
                    "attempts": state["attempt"],
                    "start_time": state["start_time"],
                    "finish_time": state["finish_time"],
                    "duration_ticks": state["duration_ticks"],
                    "failure_kind": state["failure_kind"],
                    "attempt_history": state["history"],
                }
            )
        shard_records.sort(key=lambda item: item["planned_topological_order"])

        if self.recovery_plan is not None and self.recovery_used:
            self.recovery_plan["status"] = "EXECUTED"
            self.recovery_plan["executed_replan_order"] = [
                sid for sid in self.recovery_plan["replan_order"] if self.shard_states[sid]["status"] == "ready"
            ]
            self.recovery_plan["final_ready_shard_ids"] = sorted(
                sid for sid, state in self.shard_states.items() if state["status"] == "ready"
            )

        result = {
            "ok": True,
            "tool": "wildlife-night-loader",
            "result_schema": "wildlife-loader/run-result/v1",
            "run_id": f"night-loader-{fingerprint(self.case.raw)[:16]}",
            "seed": self.case.seed,
            "status": self.status,
            "business_code": BUSINESS_STATUS_CODE.get(self.status or "", 0),
            "input_fingerprint": fingerprint(self.case.raw),
            "parsed_view_sha256": fingerprint(_parsed_view(self.case)),
            "parsed_view": _parsed_view(self.case),
            "memory_accounting": {
                "capacity_bytes": self.lease.capacity_bytes,
                "old_version_bytes": self.lease.old_version_bytes,
                "old_version_id": self.lease.old_version_id,
                "new_version_id": self.new_version_id,
                "accounting_scope": self.lease.accounting_scope,
                "load_bytes_per_tick": self.lease.load_bytes_per_tick,
                "inference_photos_per_tick": self.lease.inference_photos_per_tick,
                "rules": [
                    "分片在开始装载时按 size_bytes 预占影子显存；成功后保留为驻留分片，失败/校验失败立即释放。",
                    "full_gpu 账本从 t=0 起计入旧版本常驻字节；shadow_lease 仅核算影子分片租约，发布门另行核算新旧并存。",
                    "批处理在推理开始时固定版本归属；到达时刻不晚于切换时刻的同 tick 请求按内核事件顺序归旧版本。",
                ],
            },
            "schedule": {
                "topological_order": self.planned_order,
                "order_rule": "Kahn 拓扑；同一可装集合按 size_bytes 降序、shard_id 升序选择唯一分片",
                "shard_events": shard_records,
                "timeline": self.timeline,
            },
            "memory_ledger": {
                "capacity_bytes": self.ledger.capacity_bytes,
                "peak_bytes": self.ledger.peak_bytes,
                "peak_time": self.ledger.peak_time,
                "snapshot_count": len(self.ledger.snapshots),
                "snapshots": self.ledger.snapshots,
            },
            "batches": batches,
            "version_events": self.version_events,
            "rollback_records": self.rollback_records,
            "block_points": self.block_points,
            "publish_block": self.publish_block,
            "recovery_plan": self.recovery_plan,
            "incidents": self.incidents,
            "starvation_warnings": self.warnings,
            "summary": {
                "shard_count": len(self.case.shards),
                "ready_shard_count": sum(state["status"] == "ready" for state in self.shard_states.values()),
                "failed_shard_count": sum(
                    state["status"] in ("load_failed", "verify_failed") for state in self.shard_states.values()
                ),
                "batch_count": len(self.request_states),
                "old_version_batch_count": sum(item["used_version_id"] == self.lease.old_version_id for item in batches),
                "new_version_batch_count": sum(item["used_version_id"] == self.new_version_id for item in batches),
                "deadline_warning_count": len(self.warnings),
                "memory_block_count": len(self.block_points),
                "rollback_count": len(self.rollback_records),
                "switch_count": len(self.version_events),
                "peak_bytes": self.ledger.peak_bytes,
            },
        }
        return result


def _parsed_view(case: CaseInput) -> dict[str, Any]:
    return {
        "schema": case.schema,
        "seed": case.seed,
        "memory_lease": {
            "capacity_bytes": case.lease.capacity_bytes,
            "old_version_bytes": case.lease.old_version_bytes,
            "old_version_id": case.lease.old_version_id,
            "load_bytes_per_tick": case.lease.load_bytes_per_tick,
            "inference_photos_per_tick": case.lease.inference_photos_per_tick,
            "workspace_bytes_per_photo": case.lease.workspace_bytes_per_photo,
            "accounting_scope": case.lease.accounting_scope,
            "preexisting_transient_bytes": case.lease.preexisting_transient_bytes,
            "release_events": [
                {"time": event.time, "bytes": event.bytes, "reason": event.reason}
                for event in case.lease.release_events
            ],
        },
        "shards": [
            {
                "shard_id": shard.shard_id,
                "size_bytes": shard.size_bytes,
                "dependencies": list(shard.dependencies),
                "tensor": shard.tensor,
                "version_id": shard.version_id,
            }
            for shard in case.shards
        ],
        "requests": [
            {
                "batch_id": request.batch_id,
                "arrival_time": request.arrival_time,
                "max_latency_ticks": request.max_latency_ticks,
                "photo_count": request.photo_count,
                "workspace_bytes": request.workspace_bytes,
            }
            for request in case.requests
        ],
        "injection": dict(case.injection),
    }


def run_simulation(case: CaseInput, recover_after_failure: bool = False) -> dict[str, Any]:
    return Simulation(case, recover_after_failure=recover_after_failure).run()
