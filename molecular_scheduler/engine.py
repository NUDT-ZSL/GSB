from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any

from .accounting import build_node_ledger
from .capacity import Planner
from .errors import ValidationIssue
from .hunger import analyze_hunger, build_wait_statistics
from .models import Assignment, CapacityRejection, EventRecord, EventSpec, JobProfile
from .normalize import Dataset
from .utils import stable_json

ENGINE_VERSION = "molecular-scheduler-1.0.0"

ARRIVAL_RANK = 0
START_RANK = 20
END_RANK = 30
EXTERNAL_RANK = 40
RECOVERY_RANK = 50
MAX_EVENTS = 100000


@dataclass
class SchedulerConfig:
    hunger_threshold_seconds: float = 300.0


@dataclass
class JobRuntime:
    profile: JobProfile
    status: str = "scheduled"
    first_start: float | None = None
    schedule_attempt: int = 0
    business_failures: int = 0
    preempt_count: int = 0
    node_failure_restarts: int = 0
    current_assignment_id: str | None = None
    assignments: list[Assignment] = field(default_factory=list)
    last_placement_error: str | None = None


def job_order_key(job: JobProfile) -> tuple[Any, ...]:
    return (-job.priority, job.arrival_time, -job.gpu_count, -job.memory_mb, job.job_id)


class SchedulerEngine:
    def __init__(self, dataset: Dataset, config: SchedulerConfig | None = None) -> None:
        self.dataset = dataset
        self.config = config or SchedulerConfig()
        self.planner = Planner(dataset.nodes)
        self.heap: list[tuple[float, int, int, str, dict[str, Any]]] = []
        self.heap_seq = 0
        self.record_seq = 0
        self.processed_events = 0
        self.current_time = 0.0
        self.records: list[EventRecord] = []
        self.snapshots: list[dict[str, Any]] = []
        self.rejections: list[CapacityRejection] = []
        self.assignments: list[Assignment] = []
        self.assignment_by_id: dict[str, Assignment] = {}
        self.runtimes: dict[str, JobRuntime] = {job.job_id: JobRuntime(profile=job) for job in dataset.jobs}
        self.fault_map: dict[str, list[tuple[float, float]]] = {}
        self.initial_plan_snapshot: dict[str, Any] = {"generated_at": 0.0, "assignments": [], "unassigned": []}
        self.blocked_job_ids = self._blocked_job_ids()

    def _blocked_job_ids(self) -> set[str]:
        return {
            issue.job_id
            for issue in self.dataset.issues
            if issue.severity == "error" and issue.job_id and issue.code.startswith("JOB_")
        }

    def push_event(self, time: float, rank: int, event_type: str, payload: dict[str, Any] | None = None) -> None:
        heapq.heappush(self.heap, (float(time), int(rank), self.heap_seq, event_type, payload or {}))
        self.heap_seq += 1

    def add_record(self, time: float, event_type: str, message: str, **kwargs: Any) -> EventRecord:
        record = EventRecord(seq=len(self.records) + 1, time=round(float(time), 6), event_type=event_type, message=message, **kwargs)
        self.records.append(record)
        return record

    @property
    def active_assignments(self) -> list[Assignment]:
        return [assignment for assignment in self.assignments if assignment.status in {"scheduled", "running"}]

    def run(self) -> dict[str, Any]:
        self._build_initial_plan()
        self._push_static_events()
        self._run_event_loop()
        self._finalize_queued_jobs()
        return self._build_result()

    def _build_initial_plan(self) -> None:
        initial_assignments: list[Assignment] = []
        unassigned: list[dict[str, Any]] = []
        for job in sorted(self.dataset.jobs, key=job_order_key):
            runtime = self.runtimes[job.job_id]
            if job.job_id in self.blocked_job_ids:
                runtime.status = "validation_rejected"
                codes = [issue.code for issue in self.dataset.issues if issue.job_id == job.job_id and issue.severity == "error"]
                unassigned.append({"job_id": job.job_id, "reason_code": "VALIDATION_ERROR", "reason": "声明无法通过归一化或节点总量校验", "error_codes": codes})
                continue
            decision = self.planner.best_window(job, self.assignments, earliest=job.arrival_time, fault_map=None)
            if decision.node is None or decision.window is None:
                runtime.status = "unassigned"
                runtime.last_placement_error = "NO_FEASIBLE_WINDOW"
                reason = self._summarize_attempts(job.job_id, decision.attempts)
                unassigned.append({"job_id": job.job_id, "reason_code": "NO_FEASIBLE_WINDOW", "reason": reason, "node_attempts": [attempt.__dict__ for attempt in decision.attempts]})
                self.rejections.append(
                    CapacityRejection(
                        job_id=job.job_id,
                        node_id=None,
                        capacity_item="all_nodes",
                        requested=job.cpu_cores,
                        capacity=max((node.cpu_cores for node in self.dataset.nodes), default=0.0),
                        time=job.arrival_time,
                        reason_code="NO_FEASIBLE_WINDOW",
                        message=reason,
                    )
                )
                continue
            assignment = self._create_assignment(
                job,
                decision.node,
                decision.window,
                runtime,
                reason_code="INITIAL_PRIORITY_BEST_FIT",
                reason_detail={
                    "selection_key": ["earliest_start", "deterministic_fit_rank", "node_id"],
                    "selection_rank": list(decision.rank),
                    "earliest_start": decision.window.start_time,
                    "node_attempts": [attempt.__dict__ for attempt in decision.attempts],
                },
            )
            initial_assignments.append(assignment)

        listed_job_ids = {item["job_id"] for item in unassigned} | {assignment.job_id for assignment in initial_assignments}
        issue_groups: dict[str, list[ValidationIssue]] = {}
        for issue in self.dataset.issues:
            if issue.severity == "error" and issue.job_id and not issue.code.startswith("EVENT_"):
                issue_groups.setdefault(issue.job_id, []).append(issue)
        for job_id, job_issues in sorted(issue_groups.items()):
            if job_id in listed_job_ids:
                continue
            unassigned.append(
                {
                    "job_id": job_id,
                    "reason_code": job_issues[0].code,
                    "reason": "；".join(dict.fromkeys(issue.message for issue in job_issues)),
                    "error_codes": sorted({issue.code for issue in job_issues}),
                    "fields": sorted({issue.field_name for issue in job_issues if issue.field_name}),
                }
            )

        self.initial_plan_snapshot = {
            "generated_at_logical_time": 0.0,
            "strategy": "priority_then_arrival_then_resource_best_fit",
            "assignments": [assignment.to_dict() for assignment in initial_assignments],
            "unassigned": unassigned,
        }

    def _push_static_events(self) -> None:
        for job in self.dataset.jobs:
            self.push_event(job.arrival_time, ARRIVAL_RANK, "job_arrival", {"job_id": job.job_id})
        for assignment in self.assignments:
            self.push_event(assignment.start_time, START_RANK, "job_start", {"assignment_id": assignment.assignment_id})
            self.push_event(assignment.end_time, END_RANK, "assignment_end", {"assignment_id": assignment.assignment_id})
        for event in self.dataset.events:
            rank = RECOVERY_RANK if event.event_type == "node_recovery" else EXTERNAL_RANK
            self.push_event(event.time, rank, event.event_type, {"event": event.to_dict()})

    def _run_event_loop(self) -> None:
        while self.heap:
            _time, _rank, _seq, kind, payload = heapq.heappop(self.heap)
            self.current_time = float(_time)
            self.processed_events += 1
            if self.processed_events > MAX_EVENTS:
                raise RuntimeError(f"事件数量超过安全上限 {MAX_EVENTS}")
            handler = {
                "job_arrival": self._handle_arrival,
                "job_start": self._handle_start,
                "assignment_end": self._handle_end,
                "job_failure": self._handle_external_failure,
                "priority_preempt": self._handle_preempt,
                "node_failure": self._handle_node_failure,
                "node_recovery": self._handle_recovery,
            }.get(kind)
            if handler is None:
                self.add_record(self.current_time, kind, f"未识别事件类型 {kind}", payload=payload)
            else:
                handler(self.current_time, payload)

    def _finalize_queued_jobs(self) -> None:
        if any(runtime.status == "queued" for runtime in self.runtimes.values()):
            self.reschedule_waiting(max(self.current_time, 0.0), trigger="simulation_end")

    def _handle_arrival(self, time: float, payload: dict[str, Any]) -> None:
        job_id = payload["job_id"]
        runtime = self.runtimes[job_id]
        job = runtime.profile
        self.add_record(
            time,
            "job_arrival",
            f"作业 {job_id} 到达队列：优先级 {job.priority}，CPU {job.cpu_cores:g} 核，内存 {job.memory_mb:g} MB",
            job_id=job_id,
            state_before="not_arrived",
            state_after=runtime.status,
            payload={"arrival_time": job.arrival_time, "batch_id": job.batch_id},
        )

    def _handle_start(self, time: float, payload: dict[str, Any]) -> None:
        assignment = self.assignment_by_id.get(payload["assignment_id"])
        if assignment is None:
            return
        runtime = self.runtimes[assignment.job_id]
        if runtime.current_assignment_id != assignment.assignment_id or assignment.status != "scheduled":
            return
        assignment.status = "running"
        runtime.status = "running"
        first_start = runtime.first_start is None
        if first_start:
            runtime.first_start = time
        wait_seconds = time - runtime.profile.arrival_time
        self.add_record(
            time,
            "job_start",
            f"作业 {assignment.job_id} 第 {assignment.attempt_no} 次尝试在节点 {assignment.node_id} 启动"
            + (f"，首次启动等待 {wait_seconds:g}s" if first_start else ""),
            job_id=assignment.job_id,
            node_id=assignment.node_id,
            state_before="scheduled",
            state_after="running",
            payload={
                "assignment_id": assignment.assignment_id,
                "attempt_no": assignment.attempt_no,
                "first_start": first_start,
                "wait_to_first_start_seconds": round(wait_seconds, 6) if first_start else None,
                "gpu_ids": assignment.gpu_ids,
            },
        )

    def _handle_end(self, time: float, payload: dict[str, Any]) -> None:
        assignment = self.assignment_by_id.get(payload["assignment_id"])
        if assignment is None:
            return
        runtime = self.runtimes[assignment.job_id]
        if runtime.current_assignment_id != assignment.assignment_id or assignment.status != "running":
            return
        if runtime.business_failures < runtime.profile.failure_count:
            self._process_failure(assignment, time, source="deterministic_failure_count", reason="GENERATED_FAILURE")
        else:
            assignment.status = "completed"
            runtime.status = "completed"
            self.add_record(
                time,
                "job_completion",
                f"作业 {assignment.job_id} 在节点 {assignment.node_id} 执行完成，占用区间 [{assignment.start_time:g}, {time:g})",
                job_id=assignment.job_id,
                node_id=assignment.node_id,
                state_before="running",
                state_after="completed",
                payload={"assignment_id": assignment.assignment_id, "duration_seconds": assignment.duration_seconds},
            )
            self.reschedule_waiting(time, trigger="job_completion")

    def _process_failure(self, assignment: Assignment, time: float, *, source: str, reason: str) -> None:
        runtime = self.runtimes[assignment.job_id]
        job = runtime.profile
        assignment.status = "failed"
        assignment.end_time = time
        runtime.business_failures += 1
        can_retry = runtime.business_failures <= job.max_retries
        self.add_record(
            time,
            "job_failure",
            f"作业 {job.job_id} 第 {runtime.business_failures} 次执行失败（{reason}）"
            + ("，按重试上限回到队列" if can_retry else "，重试上限耗尽并终止"),
            job_id=job.job_id,
            node_id=assignment.node_id,
            state_before="running",
            state_after="queued" if can_retry else "failed_terminal",
            payload={
                "assignment_id": assignment.assignment_id,
                "source": source,
                "failure_number": runtime.business_failures,
                "max_retries": job.max_retries,
                "retry_allowed": can_retry,
            },
        )
        if can_retry:
            runtime.status = "queued"
            runtime.last_placement_error = None
            self.reschedule_waiting(time, trigger="job_failure")
        else:
            runtime.status = "failed_terminal"
            self.add_record(
                time,
                "job_terminated",
                f"作业 {job.job_id} 已耗尽 {job.max_retries} 次重试机会，标记为终止",
                job_id=job.job_id,
                node_id=assignment.node_id,
                state_before="queued",
                state_after="failed_terminal",
                payload={"business_failures": runtime.business_failures, "max_retries": job.max_retries},
            )
            self.capture_snapshot(time, "job_failure_exhausted")

    def _handle_external_failure(self, time: float, payload: dict[str, Any]) -> None:
        event = payload["event"]
        job_id = event["job_id"]
        runtime = self.runtimes[job_id]
        assignment = runtime.current_assignment_id and self.assignment_by_id.get(runtime.current_assignment_id)
        self.add_record(
            time,
            "external_event_received",
            f"收到事件样本：作业 {job_id} 执行失败（{event.get('reason') or event.get('event_type')}）",
            job_id=job_id,
            node_id=event.get("node_id"),
            payload={"event": event},
        )
        if assignment is not None and assignment.status == "running" and assignment.start_time <= time < assignment.end_time:
            assignment.end_time = time
            self._process_failure(assignment, time, source="event_sample", reason=event.get("reason") or "EXTERNAL_JOB_FAILURE")
            return
        if assignment is not None and assignment.status == "scheduled" and assignment.start_time >= time:
            assignment.status = "cancelled_external_failure"
            runtime.status = "queued"
            self.add_record(time, "state_transition", f"作业 {job_id} 的未来分配因外部失败事件取消并重新入队", job_id=job_id, node_id=assignment.node_id, state_before="scheduled", state_after="queued")
            self.reschedule_waiting(time, trigger="external_job_failure")
            return
        self.capture_snapshot(time, "external_job_failure_without_active_attempt")

    def _handle_preempt(self, time: float, payload: dict[str, Any]) -> None:
        event = payload["event"]
        job_id = event["job_id"]
        runtime = self.runtimes[job_id]
        job = runtime.profile
        if event.get("priority") is not None:
            job.priority = int(event["priority"])
        self.add_record(
            time,
            "priority_preempt",
            f"高优先级插队事件到达：作业 {job_id} 优先级调整为 {job.priority}",
            job_id=job_id,
            node_id=event.get("node_id"),
            state_before=runtime.status,
            state_after="queued_for_preemptive_reschedule",
            payload={"event": event, "normalized_priority": job.priority},
        )
        if runtime.status in {"completed", "failed_terminal", "validation_rejected"}:
            self.capture_snapshot(time, "priority_preempt_terminal_job")
            return
        assignment = runtime.current_assignment_id and self.assignment_by_id.get(runtime.current_assignment_id)
        if assignment is not None and assignment.status == "scheduled" and assignment.start_time > time + 1e-7:
            assignment.status = "cancelled_replan"
            runtime.status = "queued"
            self.add_record(
                time,
                "state_transition",
                f"插队作业 {job_id} 原计划分配 {assignment.node_id} @ {assignment.start_time:g} 被取消，进入抢占式重调度",
                job_id=job_id,
                node_id=assignment.node_id,
                state_before="scheduled",
                state_after="queued",
                payload={"cancelled_assignment_id": assignment.assignment_id},
            )
        elif assignment is not None and assignment.status == "running":
            runtime.status = "running"
            self.capture_snapshot(time, "priority_preempt_target_already_running")
            return
        else:
            runtime.status = "queued"
        preferred_victim = event.get("victim_job_id") or event.get("payload", {}).get("victim_job_id")
        self.reschedule_waiting(
            time,
            trigger="priority_preempt",
            preempt_job_id=job_id,
            preferred_victim_job_id=preferred_victim,
        )

    def _handle_node_failure(self, time: float, payload: dict[str, Any]) -> None:
        event = payload["event"]
        node_id = event["node_id"]
        duration = event.get("duration_seconds")
        end_time = event.get("end_time")
        if end_time is None:
            end_time = time + (float(duration) if duration is not None else 600.0)
        fault_window = (float(time), float(end_time))
        self.fault_map.setdefault(node_id, []).append(fault_window)
        self.push_event(end_time, RECOVERY_RANK, "node_recovery", {"node_id": node_id, "fault_start": time, "fault_end": end_time})
        self.add_record(
            time,
            "node_failure",
            f"节点 {node_id} 发生故障，不可用区间 [{time:g}, {end_time:g})",
            node_id=node_id,
            payload={"event": event, "fault_window": list(fault_window)},
        )
        for assignment in list(self.active_assignments):
            if assignment.node_id != node_id:
                continue
            if not (assignment.start_time < end_time - 1e-7 and assignment.end_time > time + 1e-7):
                continue
            runtime = self.runtimes[assignment.job_id]
            if assignment.start_time <= time + 1e-7 and assignment.end_time > time + 1e-7:
                assignment.end_time = time
                assignment.status = "node_failed"
                runtime.status = "queued"
                runtime.node_failure_restarts += 1
                self.add_record(
                    time,
                    "job_node_failure_interrupted",
                    f"作业 {assignment.job_id} 在节点 {node_id} 的运行被故障中断，回到队列等待重调度",
                    job_id=assignment.job_id,
                    node_id=node_id,
                    state_before="running",
                    state_after="queued",
                    payload={"assignment_id": assignment.assignment_id, "fault_end": end_time},
                )
            elif assignment.start_time >= time - 1e-7 and assignment.start_time < end_time - 1e-7:
                assignment.status = "cancelled_node_failure"
                runtime.status = "queued"
                self.add_record(
                    time,
                    "job_node_failure_cancelled",
                    f"作业 {assignment.job_id} 在故障节点 {node_id} 上的未来分配被取消",
                    job_id=assignment.job_id,
                    node_id=node_id,
                    state_before="scheduled",
                    state_after="queued",
                    payload={"assignment_id": assignment.assignment_id, "fault_window": list(fault_window)},
                )
        self.reschedule_waiting(time, trigger="node_failure")

    def _handle_recovery(self, time: float, payload: dict[str, Any]) -> None:
        node_id = payload["node_id"]
        self.add_record(time, "node_recovery", f"节点 {node_id} 故障窗口结束，恢复可调度", node_id=node_id, payload=payload)
        self.reschedule_waiting(time, trigger="node_recovery")

    def reschedule_waiting(
        self,
        now: float,
        *,
        trigger: str,
        preempt_job_id: str | None = None,
        preferred_victim_job_id: str | None = None,
    ) -> list[str]:
        created: list[str] = []
        preempt_handled = False
        for _round in range(20):
            pending = [runtime for runtime in self.runtimes.values() if runtime.status == "queued"]
            if not pending:
                break
            pending.sort(key=lambda runtime: job_order_key(runtime.profile))
            if preempt_job_id and not preempt_handled:
                pending.sort(key=lambda runtime: 0 if runtime.profile.job_id == preempt_job_id else 1)
            progressed = False
            for runtime in pending:
                if runtime.status != "queued":
                    continue
                is_preempt_target = preempt_job_id is not None and runtime.profile.job_id == preempt_job_id and not preempt_handled
                assignment = self._place_queued_job(
                    runtime,
                    now,
                    allow_preemption=is_preempt_target,
                    preferred_victim_job_id=preferred_victim_job_id if is_preempt_target else None,
                )
                if assignment is not None:
                    created.append(assignment.assignment_id)
                    progressed = True
                    if is_preempt_target:
                        preempt_handled = True
                else:
                    runtime.last_placement_error = "NO_FEASIBLE_WINDOW"
                    self.rejections.append(
                        CapacityRejection(
                            job_id=runtime.profile.job_id,
                            node_id=None,
                            capacity_item="feasible_window",
                            requested=runtime.profile.cpu_cores,
                            capacity=max((node.cpu_cores for node in self.dataset.nodes), default=0.0),
                            time=now,
                            reason_code="NO_FEASIBLE_WINDOW",
                            message=f"重调度时作业 {runtime.profile.job_id} 未找到可行窗口",
                        )
                    )
            if not progressed:
                break
        self.capture_snapshot(now, trigger)
        return created

    def _place_queued_job(
        self,
        runtime: JobRuntime,
        now: float,
        *,
        allow_preemption: bool,
        preferred_victim_job_id: str | None = None,
    ) -> Assignment | None:
        job = runtime.profile
        active = self.active_assignments
        decision = self.planner.best_window(job, active, earliest=now, fault_map=self.fault_map)
        if decision.node is not None and decision.window is not None:
            if allow_preemption and decision.window.start_time > now + 1e-7:
                preemption = self._try_preempt_victim(job, now, preferred_victim_job_id)
                if preemption is not None:
                    victim, node, window = preemption
                    return self._create_assignment(
                        job,
                        node,
                        window,
                        runtime,
                        reason_code="PREEMPTION_FILLS_FEASIBLE_GAP",
                        reason_detail={
                            "trigger_time": now,
                            "victim_job_id": victim.job_id,
                            "victim_assignment_id": victim.assignment_id,
                            "normal_earliest_start": decision.window.start_time,
                            "normal_node_id": decision.node.node_id,
                            "preempted_priority": victim.priority,
                            "new_priority": job.priority,
                        },
                    )
            return self._create_assignment(
                job,
                decision.node,
                decision.window,
                runtime,
                reason_code="RESCHEDULE_EARLIEST_FEASIBLE_BEST_FIT",
                reason_detail={
                    "trigger_time": now,
                    "selection_rank": list(decision.rank),
                    "node_attempts": [attempt.__dict__ for attempt in decision.attempts],
                },
            )
        if allow_preemption:
            preemption = self._try_preempt_victim(job, now, preferred_victim_job_id)
            if preemption is not None:
                _victim, node, window = preemption
                return self._create_assignment(job, node, window, runtime, reason_code="PREEMPTION_FILLS_FEASIBLE_GAP", reason_detail={"trigger_time": now})
        return None

    def _try_preempt_victim(
        self,
        job: JobProfile,
        now: float,
        preferred_victim_job_id: str | None = None,
    ) -> tuple[Assignment, Any, Any] | None:
        candidates: list[tuple[Assignment, Any, float]] = []
        for assignment in self.active_assignments:
            if assignment.status != "running":
                continue
            victim_runtime = self.runtimes.get(assignment.job_id)
            if victim_runtime is not None and victim_runtime.profile.priority >= job.priority:
                continue
            node = self.planner.nodes_by_id.get(assignment.node_id)
            if node is None:
                continue
            candidates.append((assignment, node, max(0.0, assignment.end_time - now)))

        feasible: list[tuple[tuple[int, float, str, str], Assignment, Any, Any]] = []
        for victim, node, remaining in candidates:
            remaining_assignments = [item for item in self.active_assignments if item.assignment_id != victim.assignment_id]
            ok, _bottleneck, _requested, _capacity, window = self.planner.check_immediate(
                job,
                node,
                remaining_assignments,
                now,
                self.fault_map.get(node.node_id, []),
            )
            if ok and window is not None:
                ranking = (victim.priority, remaining, victim.job_id, victim.assignment_id)
                feasible.append((ranking, victim, node, window))
        if not feasible:
            return None
        if preferred_victim_job_id:
            preferred_feasible = [item for item in feasible if item[1].job_id == preferred_victim_job_id]
            if preferred_feasible:
                feasible = preferred_feasible
        feasible.sort(key=lambda item: item[0])
        _ranking, victim, node, window = feasible[0]
        victim.end_time = now
        victim.status = "preempted"
        victim.preempted_by = job.job_id
        victim_runtime = self.runtimes[victim.job_id]
        victim_runtime.status = "queued"
        victim_runtime.preempt_count += 1
        self.add_record(
            now,
            "job_preempted",
            f"低优先级作业 {victim.job_id}（优先级 {victim.priority}）被 {job.job_id}（优先级 {job.priority}）抢占节点 {node.node_id}",
            job_id=victim.job_id,
            node_id=node.node_id,
            state_before="running",
            state_after="queued",
            payload={"assignment_id": victim.assignment_id, "preempted_by": job.job_id, "remaining_seconds": round(victim.end_time - now, 6)},
        )
        self.add_record(
            now,
            "preemption_allocation",
            f"插队作业 {job.job_id} 接管节点 {node.node_id} 的即时可回填空隙 [{now:g}, {now + job.duration_seconds:g})",
            job_id=job.job_id,
            node_id=node.node_id,
            payload={"victim_job_id": victim.job_id, "victim_assignment_id": victim.assignment_id, "gpu_ids": window.gpu_ids},
        )
        return victim, node, window

    def _create_assignment(
        self,
        job: JobProfile,
        node: Any,
        window: Any,
        runtime: JobRuntime,
        *,
        reason_code: str,
        reason_detail: dict[str, Any],
    ) -> Assignment:
        runtime.schedule_attempt += 1
        selected_devices = [device for device in node.gpu_devices if device.gpu_id in window.gpu_ids]
        accounted_gpu_memory = job.gpu_memory_total_mb if job.gpu_memory_mb > 0 else sum(device.memory_mb for device in selected_devices)
        assignment_id = f"{job.job_id}#alloc-{runtime.schedule_attempt:03d}#{node.node_id}@{window.start_time:.3f}"
        assignment = Assignment(
            assignment_id=assignment_id,
            job_id=job.job_id,
            batch_id=job.batch_id,
            attempt_no=runtime.schedule_attempt,
            node_id=node.node_id,
            start_time=float(window.start_time),
            end_time=float(window.end_time),
            duration_seconds=job.duration_seconds,
            priority=job.priority,
            cpu_cores=job.cpu_cores,
            memory_mb=job.memory_mb,
            storage_mb=job.storage_mb,
            gpu_count=job.gpu_count,
            gpu_memory_mb=accounted_gpu_memory,
            gpu_ids=list(window.gpu_ids),
            status="scheduled",
            reason_code=reason_code,
            reason_detail=reason_detail,
        )
        self.assignments.append(assignment)
        self.assignment_by_id[assignment.assignment_id] = assignment
        runtime.assignments.append(assignment)
        runtime.current_assignment_id = assignment.assignment_id
        runtime.status = "scheduled"
        runtime.last_placement_error = None
        self.push_event(assignment.start_time, START_RANK, "job_start", {"assignment_id": assignment.assignment_id})
        self.push_event(assignment.end_time, END_RANK, "assignment_end", {"assignment_id": assignment.assignment_id})
        return assignment

    def capture_snapshot(self, time: float, trigger: str) -> dict[str, Any]:
        assignments = []
        for job_id in sorted(self.runtimes):
            runtime = self.runtimes[job_id]
            if runtime.assignments:
                assignments.append(runtime.assignments[-1].to_dict())
        snapshot = {
            "snapshot_seq": len(self.snapshots) + 1,
            "time": round(float(time), 6),
            "trigger": trigger,
            "event_seq": len(self.records),
            "assignments": assignments,
            "queued_jobs": [job_id for job_id, runtime in self.runtimes.items() if runtime.status == "queued"],
        }
        self.snapshots.append(snapshot)
        return snapshot

    def _summarize_attempts(self, job_id: str, attempts: list[Any]) -> str:
        if not attempts:
            return f"作业 {job_id} 没有可用节点"
        parts = [f"{attempt.node_id}:{attempt.bottleneck or 'no_window'}" for attempt in attempts]
        return f"作业 {job_id} 在所有节点均无连续可行区间: {'; '.join(parts)}"

    def _build_result(self) -> dict[str, Any]:
        horizon = max(
            [0.0, self.current_time]
            + [record.time for record in self.records]
            + [assignment.end_time for assignment in self.assignments]
            + [end for windows in self.fault_map.values() for _start, end in windows]
        )
        node_ledger, violations = build_node_ledger(self.dataset.nodes, self.assignments, horizon=horizon)
        wait_rows = build_wait_statistics(self.dataset, self.runtimes)
        hunger_reports = analyze_hunger(self.dataset, wait_rows, self.assignments, self.fault_map, self.config.hunger_threshold_seconds)
        abnormal_jobs = self._build_abnormal_jobs()
        final_assignments = []
        for job_id in sorted(self.runtimes):
            runtime = self.runtimes[job_id]
            if runtime.assignments:
                final_assignments.append(runtime.assignments[-1].to_dict())

        status_counts: dict[str, int] = {}
        for runtime in self.runtimes.values():
            status_counts[runtime.status] = status_counts.get(runtime.status, 0) + 1
        issue_counts: dict[str, int] = {}
        for issue in self.dataset.issues:
            issue_counts[issue.severity] = issue_counts.get(issue.severity, 0) + 1

        return {
            "run_id": f"RUN-{self.dataset.input_hash[:16]}" if self.dataset.input_hash else "RUN-INLINE",
            "engine_version": ENGINE_VERSION,
            "batch_id": self.dataset.batch_id,
            "seed": self.dataset.seed,
            "input_hash": self.dataset.input_hash,
            "hunger_threshold_seconds": self.config.hunger_threshold_seconds,
            "logical_horizon": round(horizon, 6),
            "initial_plan": self.initial_plan_snapshot,
            "assignments": final_assignments,
            "assignment_history": [assignment.to_dict() for assignment in self.assignments],
            "events": [record.to_dict() for record in self.records],
            "reschedule_snapshots": self.snapshots,
            "node_ledger": node_ledger,
            "wait_statistics": wait_rows,
            "hunger_reports": hunger_reports,
            "validation_issues": [issue.to_dict() for issue in self.dataset.issues],
            "abnormal_jobs": abnormal_jobs,
            "capacity_rejections": [rejection.to_dict() for rejection in self.rejections],
            "capacity_violations": violations,
            "summary": {
                "job_total": len(self.dataset.jobs),
                "node_total": len(self.dataset.nodes),
                "event_total": len(self.records),
                "assignment_attempt_total": len(self.assignments),
                "reschedule_snapshot_total": len(self.snapshots),
                "ledger_segment_total": sum(len(node["segments"]) for node in node_ledger),
                "hunger_job_total": len(hunger_reports),
                "capacity_violation_total": len(violations),
                "capacity_rejection_total": len(self.rejections),
                "validation_issue_total": len(self.dataset.issues),
                "issue_counts": issue_counts,
                "job_status_counts": status_counts,
            },
        }

    def _build_abnormal_jobs(self) -> list[dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
        for issue in self.dataset.issues:
            if not issue.job_id or issue.severity != "error":
                continue
            item = grouped.setdefault(
                issue.job_id,
                {"job_id": issue.job_id, "error_codes": [], "fields": [], "messages": []},
            )
            item["error_codes"].append(issue.code)
            if issue.field_name:
                item["fields"].append(issue.field_name)
            item["messages"].append(issue.message)
        for entry in grouped.values():
            entry["error_codes"] = sorted(set(entry["error_codes"]))
            entry["fields"] = sorted(set(entry["fields"]))
        return sorted(grouped.values(), key=lambda item: item["job_id"])


def run_schedule(dataset: Dataset, config: SchedulerConfig | None = None) -> dict[str, Any]:
    return SchedulerEngine(dataset, config).run()


def canonical_result_hash(result: dict[str, Any]) -> str:
    return stable_json(result)
