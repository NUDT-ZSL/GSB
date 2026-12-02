"""主流程事件驱动调度器。

按逻辑时刻推进：同一时刻严格按
``配额声明生效 -> 容量变化 -> 外部完成释放 -> 提交入队 -> 派生任务完成释放
-> 准入轮`` 的顺序处理。准入轮使用统一组合排序规则：

    rank_key = (-priority_level, -(t - submit_time), submit_time, task_id)

即“优先级等级优先，同级按已等待时长降序，再以提交时刻、任务标识兜底”，
保证完全可复现。贪心扫描排序后的候选，依次校验仪器能力覆盖与空闲槽位、
配额窗余额；准入即分配确定性最优适配仪器（空闲槽最少者优先，id 兜底），
其余任务按同一规则重排队并记录每项排队依据。
"""

from __future__ import annotations

import copy
import heapq
from dataclasses import dataclass, field
from typing import Any

from .model import Event, QuotaSpec, Task, UnifiedBundle, event_sort_key
from .quota import QuotaLedger


@dataclass
class Assignment:
    task_id: str
    instrument_id: str
    start_time: int
    end_time: int
    duration_min: int


@dataclass
class TaskState:
    task: Task
    status: str = "future"  # future | waiting | running | completed
    admit_time: int | None = None
    instrument_id: str | None = None
    end_time: int | None = None
    rounds_queued: int = 0


@dataclass
class RunResult:
    run_id: str
    seed: int
    mode: str
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    records: list[dict[str, Any]] = field(default_factory=list)
    queue_at: dict[int, list[str]] = field(default_factory=dict)
    admission_order: list[dict[str, Any]] = field(default_factory=list)
    task_final: dict[str, dict[str, Any]] = field(default_factory=dict)
    ledger: QuotaLedger | None = None
    timeline: list[dict[str, Any]] = field(default_factory=list)
    config_history: list[dict[str, Any]] = field(default_factory=list)
    queue_position_history: list[dict[str, Any]] = field(default_factory=list)

    def records_for_task(self, task_id: str) -> list[dict[str, Any]]:
        return [r for r in self.records if r["task_id"] == task_id]

    def trace_view(self) -> dict[str, Any]:
        return engine_trace_view(self)


def rank_key_of(task: Task, t: int) -> list[int | str]:
    waited = t - task.submit_time
    return [-task.priority_level, -waited, task.submit_time, task.task_id]


def engine_trace_view(result: RunResult) -> dict[str, Any]:
    """把运行结果整理为与参考排队器同构的可比对 trace。"""
    balances: dict[int, dict[str, Any]] = {}
    if result.ledger is not None:
        for cp in result.checkpoints:
            balances[cp["time"]] = result.ledger.balance_at(cp["time"])
    records_by_task: dict[str, list[dict[str, Any]]] = {}
    for rec in result.records:
        records_by_task.setdefault(rec["task_id"], []).append(
            {
                "time": rec["time"],
                "decision": rec["decision"],
                "rank_no": rec.get("rank_no"),
                "queue_position": rec.get("queue_position"),
                "instrument_id": rec.get("instrument_id"),
                "waited": rec.get("waited"),
                "priority_level": rec.get("priority_level"),
                "rank_key": rec.get("rank_key"),
                "reason": rec.get("reason"),
                "quota_spec_id": rec.get("quota_spec_id"),
            }
        )
    for rows in records_by_task.values():
        rows.sort(key=lambda r: (r["time"], r.get("rank_no") or 0))
    return {
        "run_id": result.run_id,
        "checkpoint_times": [cp["time"] for cp in result.checkpoints],
        "checkpoints": result.checkpoints,
        "queue_at": {t: list(order) for t, order in result.queue_at.items()},
        "records_by_task": records_by_task,
        "admission_order": [dict(item) for item in result.admission_order],
        "balances": balances,
        "task_final": dict(result.task_final),
    }


class Scheduler:
    def __init__(
        self,
        bundle: UnifiedBundle,
        norm: Any | None = None,
        events: list[Event] | None = None,
        run_id: str = "full",
        mode: str = "main",
    ) -> None:
        self.bundle = bundle
        self.norm = norm
        self.events = sorted(events if events is not None else bundle.events, key=event_sort_key)
        self.run_id = run_id
        self.mode = mode
        self.task_map = bundle.task_map()
        self.inst_map = bundle.instrument_map()
        self.specs_by_doc = bundle.specs_by_doc()

        self.inst_slots: dict[str, int] = {i.instrument_id: i.slots for i in bundle.instruments}
        self.baseline_busy: dict[str, int] = {
            iid: sum(j.slots for j in bundle.baseline_jobs if j.instrument_id == iid)
            for iid in self.inst_slots
        }
        self.inst_running_count: dict[str, int] = {iid: 0 for iid in self.inst_slots}
        self.running: dict[str, Assignment] = {}
        self.task_states: dict[str, TaskState] = {}
        self.waiting: list[TaskState] = []
        self.active_specs: dict[tuple[str, str], QuotaSpec] = {}
        self.heap: list[tuple[int, str, int]] = []
        self._heap_counter = 0
        self.e_idx = 0
        self._admit_seq = 0

        self.ledger = QuotaLedger()
        self.checkpoints: list[dict[str, Any]] = []
        self.records: list[dict[str, Any]] = []
        self.queue_at: dict[int, list[str]] = {}
        self.admission_order: list[dict[str, Any]] = []
        self.timeline: list[dict[str, Any]] = []
        self.config_history: list[dict[str, Any]] = []
        self.queue_position_history: list[dict[str, Any]] = []
        self._current_cp_index = 0

    # -- 公共入口 ----------------------------------------------------------
    def run(self) -> RunResult:
        self._loop(cutoff=None)
        return self.build_result()

    def run_until(self, cutoff_time: int) -> RunResult:
        """处理所有逻辑时刻严格小于 ``cutoff_time`` 的出现（变更前检查点）。"""
        self._loop(cutoff=cutoff_time)
        return self.build_result()

    def run_remaining(self) -> RunResult:
        """从当前检查点继续处理到时间线耗尽。"""
        self._loop(cutoff=None)
        return self.build_result()

    def build_result(self) -> RunResult:
        task_final: dict[str, dict[str, Any]] = {}
        for tid, state in self.task_states.items():
            task = state.task
            task_final[tid] = {
                "task_id": tid,
                "status": state.status,
                "submit_time": task.submit_time,
                "priority_level": task.priority_level,
                "priority_raw": task.priority_raw,
                "reservation_id": task.reservation_id,
                "required_cap": task.required_cap,
                "duration_min": task.duration_min,
                "admit_time": state.admit_time,
                "instrument_id": state.instrument_id,
                "end_time": state.end_time,
                "wait_min": (state.admit_time - task.submit_time)
                if state.admit_time is not None else None,
                "rounds_queued": state.rounds_queued,
            }
        return RunResult(
            run_id=self.run_id, seed=self.bundle.seed, mode=self.mode,
            checkpoints=self.checkpoints, records=self.records, queue_at=self.queue_at,
            admission_order=self.admission_order, task_final=task_final, ledger=self.ledger,
            timeline=self.timeline, config_history=self.config_history,
            queue_position_history=self.queue_position_history,
        )

    def capture_state(self) -> dict[str, Any]:
        """单次 deepcopy 整包可变状态，保留 waiting/task_states 共享引用。"""
        return copy.deepcopy({
            "inst_slots": self.inst_slots,
            "baseline_busy": self.baseline_busy,
            "inst_running_count": self.inst_running_count,
            "running": self.running,
            "task_states": self.task_states,
            "active_specs": self.active_specs,
            "heap": self.heap,
            "e_idx": self.e_idx,
            "admit_seq": self._admit_seq,
            "heap_counter": self._heap_counter,
            "ledger": self.ledger,
        })

    def restore_state(self, snap: dict[str, Any]) -> None:
        self.inst_slots = snap["inst_slots"]
        self.baseline_busy = snap["baseline_busy"]
        self.inst_running_count = snap["inst_running_count"]
        self.running = snap["running"]
        self.task_states = snap["task_states"]
        self.active_specs = snap["active_specs"]
        self.heap = snap["heap"]
        self.e_idx = snap["e_idx"]
        self._admit_seq = snap["admit_seq"]
        self._heap_counter = snap["heap_counter"]
        self.ledger = snap["ledger"]
        self.waiting = [state for state in self.task_states.values() if state.status == "waiting"]

    # -- 主循环 ------------------------------------------------------------
    def _loop(self, cutoff: int | None) -> None:
        while True:
            next_input = self.events[self.e_idx].time if self.e_idx < len(self.events) else None
            next_derived = self.heap[0][0] if self.heap else None
            upcoming = [t for t in (next_input, next_derived) if t is not None]
            if not upcoming:
                return
            t = min(upcoming)
            if cutoff is not None and t >= cutoff:
                return
            self._process_time(t)

    def _process_time(self, t: int) -> None:
        cp_index = len(self.checkpoints)
        self._current_cp_index = cp_index
        trigger_seqs: list[int] = []
        trigger_kinds: list[str] = []
        baseline_released: list[dict[str, Any]] = []

        while self.e_idx < len(self.events) and self.events[self.e_idx].time == t:
            ev = self.events[self.e_idx]
            self.e_idx += 1
            trigger_seqs.append(ev.seq)
            trigger_kinds.append(ev.kind)
            self._apply_event(ev, t, baseline_released)

        derived_completed: list[dict[str, Any]] = []
        while self.heap and self.heap[0][0] == t:
            end_time, task_id, _counter = heapq.heappop(self.heap)
            self._complete_derived(task_id, end_time, derived_completed)

        admitted_now = self._admission_round(t)

        self.checkpoints.append({
            "index": cp_index,
            "time": t,
            "trigger_seqs": trigger_seqs,
            "trigger_kinds": trigger_kinds,
            "queue_order": list(self.queue_at.get(t, [])),
            "admitted": admitted_now,
            "derived_completed": derived_completed,
            "baseline_released": baseline_released,
        })

    # -- 事件应用 ----------------------------------------------------------
    def _apply_event(self, ev: Event, t: int, baseline_released: list[dict[str, Any]]) -> None:
        data = ev.data
        if ev.kind == "quota_decl":
            doc_id = str(data["doc_id"])
            specs = self.specs_by_doc.get(doc_id, [])
            for spec in specs:
                self.active_specs[spec.spec_key] = spec
                self.ledger.apply_spec(spec, t)
            self.config_history.append({
                "time": t, "seq": ev.seq, "kind": "quota_decl", "doc_id": doc_id,
                "reservation_id": data.get("reservation_id"),
                "schema_version": data.get("schema_version"), "revision": data.get("revision"),
                "spec_count": len(specs),
            })
            self.timeline.append({"time": t, "seq": ev.seq, "kind": "quota_decl", "doc_id": doc_id})

        elif ev.kind == "capacity_change":
            instrument_id = str(data["instrument_id"])
            new_slots = int(data["slots"])
            old_slots = self.inst_slots.get(instrument_id)
            self.inst_slots[instrument_id] = new_slots
            self.config_history.append({
                "time": t, "seq": ev.seq, "kind": "capacity_change",
                "instrument_id": instrument_id, "old_slots": old_slots, "new_slots": new_slots,
                "delta": data.get("delta"), "reason": data.get("reason"),
                "recompute_scenario": data.get("recompute_scenario"),
            })
            self.timeline.append({
                "time": t, "seq": ev.seq, "kind": "capacity_change",
                "instrument_id": instrument_id, "old_slots": old_slots, "new_slots": new_slots,
            })

        elif ev.kind == "complete":
            instrument_id = str(data["instrument_id"])
            slots = int(data.get("slots", 1))
            self.baseline_busy[instrument_id] = max(0, self.baseline_busy.get(instrument_id, 0) - slots)
            item = {"job_id": data.get("job_id"), "instrument_id": instrument_id, "slots": slots}
            baseline_released.append(item)
            self.timeline.append({"time": t, "seq": ev.seq, "kind": "complete", **item})

        elif ev.kind == "submit":
            task_id = str(data["task_id"])
            task = self.task_map[task_id]
            state = TaskState(task=task, status="waiting", admit_time=None)
            self.task_states[task_id] = state
            self.waiting.append(state)
            self.timeline.append({"time": t, "seq": ev.seq, "kind": "submit", "task_id": task_id})

    def _complete_derived(self, task_id: str, end_time: int,
                          derived_completed: list[dict[str, Any]]) -> None:
        assignment = self.running.pop(task_id, None)
        state = self.task_states.get(task_id)
        if assignment is not None:
            self.inst_running_count[assignment.instrument_id] = max(
                0, self.inst_running_count.get(assignment.instrument_id, 0) - 1
            )
            if state is not None:
                state.status = "completed"
                state.end_time = end_time
            derived_completed.append({
                "task_id": task_id, "instrument_id": assignment.instrument_id,
                "end_time": end_time, "duration_min": assignment.duration_min,
            })
            self.timeline.append({
                "time": end_time, "kind": "derived_complete", "task_id": task_id,
                "instrument_id": assignment.instrument_id,
            })

    # -- 准入轮 ------------------------------------------------------------
    def _free_slots(self, instrument_id: str) -> int:
        return (
            self.inst_slots.get(instrument_id, 0)
            - self.inst_running_count.get(instrument_id, 0)
            - self.baseline_busy.get(instrument_id, 0)
        )

    def _select_spec(self, task: Task) -> QuotaSpec | None:
        candidates = [
            spec for spec in self.active_specs.values()
            if spec.reservation_id == task.reservation_id and spec.covers_task(task, task.submit_time)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda s: (s.effective_time, s.revision, s.spec_id))
        return candidates[-1]

    def _admission_round(self, t: int) -> list[str]:
        candidates = [state for state in self.waiting if state.status == "waiting"]
        ranked = sorted(candidates, key=lambda state: rank_key_of(state.task, t))
        admitted_now: list[str] = []

        for rank_no, state in enumerate(ranked, start=1):
            task = state.task
            waited = t - task.submit_time
            rkey = rank_key_of(task, t)

            capable = [inst for inst in self.bundle.instruments if inst.covers(task.required_cap)]
            feasible_inst = [inst for inst in capable if self._free_slots(inst.instrument_id) > 0]
            feasible_inst.sort(key=lambda inst: (self._free_slots(inst.instrument_id), inst.instrument_id))

            spec = self._select_spec(task)
            quota_ok = spec is not None and self.ledger.can_afford(spec, task.duration_min)

            blockers: list[str] = []
            if not capable:
                blockers.append(f"no_instrument_capability:{task.required_cap}")
            if not feasible_inst:
                blockers.append(f"no_free_slot:{task.required_cap}")
            if spec is None:
                blockers.append("no_quota_cover")
            elif not quota_ok:
                blockers.append(
                    f"quota_exceeded:{spec.spec_key}:used={self.ledger.used_now(spec)}"
                    f":limit={spec.limit_min}:need={task.duration_min}"
                )

            if spec is not None:
                self.ledger.place_hold(
                    t, spec, task.task_id, task.duration_min,
                    f"准入轮评估预占 rank_no={rank_no} key={rkey}",
                )

            if feasible_inst and spec is not None and quota_ok:
                instrument = feasible_inst[0]
                if not instrument.covers(task.required_cap):  # 能力覆盖硬校验
                    raise RuntimeError(
                        f"能力覆盖校验失败：任务 {task.task_id} 需要 {task.required_cap}，"
                        f"仪器 {instrument.instrument_id} 能力 {instrument.capabilities}"
                    )
                self._admit(state, instrument.instrument_id, t, waited, rank_no)
                self.ledger.convert_to_debit(
                    t, spec, task.task_id, task.duration_min, instrument.instrument_id
                )
                admitted_now.append(task.task_id)
                reason = (
                    f"立即调度至 {instrument.instrument_id}（能力覆盖 {task.required_cap}）；"
                    f"组合排序 rank_no={rank_no}，rank_key={rkey}；"
                    f"优先级 {task.priority_raw}->L{task.priority_level}，已等待 {waited} 分钟"
                )
                decision = "admit"
                position: int | None = None
                quota_spec_id = spec.spec_id
            else:
                self.ledger.release_squeezed(
                    t, spec, task.task_id, task.duration_min, ";".join(blockers) or "rank_cutoff",
                )
                state.rounds_queued += 1
                reason = (
                    f"排队等待：{'; '.join(blockers)}；组合排序 rank_no={rank_no}，rank_key={rkey}；"
                    f"优先级 {task.priority_raw}->L{task.priority_level}，已等待 {waited} 分钟，"
                    f"按同一规则参与下一轮重排"
                )
                decision = "queue"
                position = None
                quota_spec_id = spec.spec_id if spec is not None else None

            self.records.append({
                "run_id": self.run_id,
                "checkpoint_index": self._current_cp_index,
                "time": t,
                "task_id": task.task_id,
                "reservation_id": task.reservation_id,
                "required_cap": task.required_cap,
                "priority_level": task.priority_level,
                "priority_raw": task.priority_raw,
                "waited": waited,
                "rank_no": rank_no,
                "rank_key": rkey,
                "decision": decision,
                "queue_position": position,
                "instrument_id": state.instrument_id if decision == "admit" else None,
                "quota_spec_id": quota_spec_id,
                "quota_amount": task.duration_min,
                "reason": reason,
                "blockers": blockers,
            })

        # 轮后统一重排队并记录全局队列位置
        still_waiting = sorted(
            [state for state in self.waiting if state.status == "waiting"],
            key=lambda state: rank_key_of(state.task, t),
        )
        queue_order = [state.task.task_id for state in still_waiting]
        self.queue_at[t] = queue_order
        for position, state in enumerate(still_waiting, start=1):
            task = state.task
            self.queue_position_history.append({
                "run_id": self.run_id, "time": t, "task_id": task.task_id,
                "position": position, "priority_level": task.priority_level,
                "waited": t - task.submit_time,
                "rank_key": rank_key_of(task, t),
            })
            for record in reversed(self.records):
                if record["time"] == t and record["task_id"] == task.task_id:
                    record["queue_position"] = position
                    break
        return admitted_now

    def _admit(self, state: TaskState, instrument_id: str, t: int, waited: int,
               rank_no: int) -> None:
        task = state.task
        end_time = t + task.duration_min
        state.status = "running"
        state.admit_time = t
        state.instrument_id = instrument_id
        state.end_time = end_time
        assignment = Assignment(
            task_id=task.task_id, instrument_id=instrument_id,
            start_time=t, end_time=end_time, duration_min=task.duration_min,
        )
        self.running[task.task_id] = assignment
        self.inst_running_count[instrument_id] = self.inst_running_count.get(instrument_id, 0) + 1
        self._heap_counter += 1
        heapq.heappush(self.heap, (end_time, task.task_id, self._heap_counter))
        self._admit_seq += 1
        self.admission_order.append({
            "admit_seq": self._admit_seq,
            "task_id": task.task_id,
            "time": t,
            "instrument_id": instrument_id,
            "wait_min": waited,
            "duration_min": task.duration_min,
            "rank_no": rank_no,
            "reservation_id": task.reservation_id,
            "required_cap": task.required_cap,
            "priority_level": task.priority_level,
        })


def run_simulation(
    bundle: UnifiedBundle,
    norm: Any | None = None,
    events: list[Event] | None = None,
    run_id: str = "full",
    mode: str = "main",
) -> RunResult:
    """便捷入口：构建并运行一个调度器，返回完整 :class:`RunResult`。"""
    scheduler = Scheduler(bundle, norm=norm, events=events, run_id=run_id, mode=mode)
    return scheduler.run()
