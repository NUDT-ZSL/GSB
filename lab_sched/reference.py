"""独立参考排队器（真值实现）。

与主流程 ``engine.Scheduler`` 共享同一套归一任务模型与事件流（这是验收
约定的“同一任务模型和事件流”），但采用独立编写的时间线循环、排序与
配额余额记账：
- 事件按时刻分组推进，完成事件用最小堆管理；
- 排序键与准入规则在本模块内重新实现一遍；
- 配额余额用本模块自己的计数器在每个检查点快照，不使用 ``quota.QuotaLedger``。

其逐任务裁决、队列顺序、准入顺序与配额余额用于核对主流程结果。
"""

from __future__ import annotations

import heapq
from typing import Any

from .generator import generate
from .model import UnifiedBundle, canonical_json, event_sort_key
from .normalize import normalize_raw

INF = 10**18


def _ref_rank_key(task: Any, t: int) -> list[int | str]:
    return [-task.priority_level, -(t - task.submit_time), task.submit_time, task.task_id]


def run_reference(bundle: UnifiedBundle) -> dict[str, Any]:
    """对统一 bundle 运行参考排队器，返回与 ``engine.trace_view`` 同构的 trace。"""
    tasks = bundle.task_map()
    instruments = bundle.instruments
    events = sorted(bundle.events, key=event_sort_key)
    specs_by_doc = bundle.specs_by_doc()

    slots: dict[str, int] = {inst.instrument_id: inst.slots for inst in instruments}
    baseline_busy: dict[str, int] = {
        iid: sum(job.slots for job in bundle.baseline_jobs if job.instrument_id == iid)
        for iid in slots
    }
    running_count: dict[str, int] = {iid: 0 for iid in slots}
    running: dict[str, dict[str, Any]] = {}

    status: dict[str, str] = {tid: "future" for tid in tasks}
    admit_info: dict[str, dict[str, Any]] = {}
    waiting: list[str] = []

    active_spec: dict[tuple[str, str], Any] = {}
    quota_used: dict[tuple[str, str], int] = {}
    quota_limit: dict[tuple[str, str], int] = {}
    debits: list[dict[str, Any]] = []

    heap: list[tuple[int, str, int]] = []
    heap_clock = 0
    event_index = 0
    admit_seq = 0

    checkpoints: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    queue_at: dict[int, list[str]] = {}
    admission_order: list[dict[str, Any]] = []
    balances: dict[int, dict[str, Any]] = {}

    def free_slots(instrument_id: str) -> int:
        return slots[instrument_id] - running_count[instrument_id] - baseline_busy[instrument_id]

    def pick_spec(task: Any) -> Any | None:
        matched = [
            spec for spec in active_spec.values()
            if spec.reservation_id == task.reservation_id
            and spec.window_start <= task.submit_time < spec.window_end
            and (not spec.cap_scope or task.required_cap in spec.cap_scope)
        ]
        if not matched:
            return None
        matched.sort(key=lambda s: (s.effective_time, s.revision, s.spec_id))
        return matched[-1]

    while event_index < len(events) or heap:
        next_event_time = events[event_index].time if event_index < len(events) else INF
        next_done_time = heap[0][0] if heap else INF
        t = min(next_event_time, next_done_time)

        trigger_seqs: list[int] = []
        trigger_kinds: list[str] = []
        baseline_released: list[dict[str, Any]] = []

        # --- 处理该时刻的全部输入事件（流内已按相位排序）---
        while event_index < len(events) and events[event_index].time == t:
            ev = events[event_index]
            event_index += 1
            trigger_seqs.append(ev.seq)
            trigger_kinds.append(ev.kind)
            data = ev.data

            if ev.kind == "quota_decl":
                for spec in specs_by_doc.get(str(data["doc_id"]), []):
                    active_spec[spec.spec_key] = spec
                    quota_limit[spec.spec_key] = spec.limit_min
                    quota_used.setdefault(spec.spec_key, 0)

            elif ev.kind == "capacity_change":
                slots[str(data["instrument_id"])] = int(data["slots"])

            elif ev.kind == "complete":
                iid = str(data["instrument_id"])
                amount = int(data.get("slots", 1))
                baseline_busy[iid] = max(0, baseline_busy.get(iid, 0) - amount)
                baseline_released.append({"job_id": data.get("job_id"),
                                          "instrument_id": iid, "slots": amount})

            elif ev.kind == "submit":
                tid = str(data["task_id"])
                status[tid] = "waiting"
                waiting.append(tid)

        # --- 处理该时刻到期的派生任务完成（释放仪器槽位）---
        derived_completed: list[dict[str, Any]] = []
        while heap and heap[0][0] == t:
            end_time, tid, _counter = heapq.heappop(heap)
            assignment = running.pop(tid, None)
            if assignment is not None:
                running_count[assignment["instrument_id"]] -= 1
                status[tid] = "completed"
                derived_completed.append({"task_id": tid,
                                          "instrument_id": assignment["instrument_id"],
                                          "end_time": end_time})

        # --- 准入轮：独立实现的排序-扫描-分配 ---
        ranked = sorted(waiting, key=lambda tid: _ref_rank_key(tasks[tid], t))
        admitted_now: list[str] = []
        round_records: list[dict[str, Any]] = []

        for rank_no, tid in enumerate(ranked, start=1):
            task = tasks[tid]
            waited = t - task.submit_time
            rkey = _ref_rank_key(task, t)

            options: list[tuple[int, str, Any]] = []
            for inst in instruments:
                if task.required_cap in inst.capabilities and free_slots(inst.instrument_id) > 0:
                    options.append((free_slots(inst.instrument_id), inst.instrument_id, inst))
            options.sort(key=lambda item: (item[0], item[1]))

            spec = pick_spec(task)
            key = spec.spec_key if spec is not None else None
            quota_ok = (
                spec is not None
                and quota_used.get(key, 0) + task.duration_min <= quota_limit.get(key, spec.limit_min)
            )

            if options and spec is not None and quota_ok:
                _free, instrument_id, instrument = options[0]
                if task.required_cap not in instrument.capabilities:
                    raise RuntimeError(f"参考器能力覆盖校验失败: {tid} -> {instrument_id}")

                running_count[instrument_id] += 1
                end_time = t + task.duration_min
                running[tid] = {"instrument_id": instrument_id, "end_time": end_time}
                heap_clock += 1
                heapq.heappush(heap, (end_time, tid, heap_clock))

                quota_used[key] = quota_used.get(key, 0) + task.duration_min
                debits.append({"time": t, "task_id": tid, "reservation_id": task.reservation_id,
                               "window_id": spec.window_id, "spec_id": spec.spec_id,
                               "amount_min": task.duration_min, "instrument_id": instrument_id})

                status[tid] = "running"
                admit_info[tid] = {"admit_time": t, "instrument_id": instrument_id,
                                    "end_time": end_time, "wait_min": waited}
                admit_seq += 1
                admission_order.append({
                    "admit_seq": admit_seq, "task_id": tid, "time": t,
                    "instrument_id": instrument_id, "wait_min": waited,
                    "duration_min": task.duration_min, "rank_no": rank_no,
                    "reservation_id": task.reservation_id,
                    "required_cap": task.required_cap,
                    "priority_level": task.priority_level,
                })
                admitted_now.append(tid)
                round_records.append({
                    "time": t, "task_id": tid, "decision": "admit", "rank_no": rank_no,
                    "queue_position": None, "instrument_id": instrument_id, "waited": waited,
                    "priority_level": task.priority_level, "rank_key": rkey,
                    "quota_spec_id": spec.spec_id,
                    "reason": f"reference admit {instrument_id}",
                })
            else:
                blockers = []
                if not any(task.required_cap in inst.capabilities for inst in instruments):
                    blockers.append("no_instrument_capability")
                if not options:
                    blockers.append("no_free_slot")
                if spec is None:
                    blockers.append("no_quota_cover")
                elif not quota_ok:
                    blockers.append("quota_exceeded")
                round_records.append({
                    "time": t, "task_id": tid, "decision": "queue", "rank_no": rank_no,
                    "queue_position": None, "instrument_id": None, "waited": waited,
                    "priority_level": task.priority_level, "rank_key": rkey,
                    "quota_spec_id": spec.spec_id if spec else None,
                    "reason": "reference queue: " + ",".join(blockers),
                })

        # 轮后队列位置（独立排序）
        still_waiting = sorted(
            [tid for tid in waiting if status[tid] == "waiting"],
            key=lambda tid: _ref_rank_key(tasks[tid], t),
        )
        queue_at[t] = list(still_waiting)
        position_by_task = {tid: pos for pos, tid in enumerate(still_waiting, start=1)}
        for rec in round_records:
            if rec["decision"] == "queue":
                rec["queue_position"] = position_by_task[rec["task_id"]]
        records.extend(round_records)
        waiting = list(still_waiting)

        # 独立配额余额快照
        snap_balances: dict[str, dict[str, Any]] = {}
        for key in sorted(set(quota_limit) | set(quota_used)):
            lim = quota_limit.get(key, 0)
            used = quota_used.get(key, 0)
            snap_balances[f"{key[0]}|{key[1]}"] = {
                "reservation_id": key[0], "window_id": key[1],
                "limit_min": lim, "used_min": used, "held_min": 0,
                "remaining_min": lim - used if lim else None,
            }
        balances[t] = snap_balances

        checkpoints.append({
            "index": len(checkpoints), "time": t, "trigger_seqs": trigger_seqs,
            "trigger_kinds": trigger_kinds, "queue_order": list(still_waiting),
            "admitted": admitted_now, "derived_completed": derived_completed,
            "baseline_released": baseline_released,
        })

    records_by_task: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        records_by_task.setdefault(rec["task_id"], []).append(rec)
    for rows in records_by_task.values():
        rows.sort(key=lambda r: (r["time"], r.get("rank_no") or 0))

    task_final: dict[str, dict[str, Any]] = {}
    for tid, task in tasks.items():
        info = admit_info.get(tid)
        task_final[tid] = {
            "task_id": tid, "status": status[tid],
            "submit_time": task.submit_time, "priority_level": task.priority_level,
            "priority_raw": task.priority_raw, "reservation_id": task.reservation_id,
            "required_cap": task.required_cap, "duration_min": task.duration_min,
            "admit_time": info["admit_time"] if info else None,
            "instrument_id": info["instrument_id"] if info else None,
            "end_time": info["end_time"] if info else None,
            "wait_min": info["wait_min"] if info else None,
            "rounds_queued": None,
        }

    trace = {
        "run_id": "reference",
        "checkpoint_times": [cp["time"] for cp in checkpoints],
        "checkpoints": checkpoints,
        "queue_at": queue_at,
        "records_by_task": records_by_task,
        "admission_order": admission_order,
        "balances": balances,
        "task_final": task_final,
    }
    return {"trace": trace, "debits": debits, "checkpoints": checkpoints,
            "records": records, "admission_order": admission_order}


def rebuild_and_check_seed(seed: int, original_raw: Any) -> dict[str, Any]:
    """独立从种子重建输入，并与主流程原始包做确定性一致性比对。"""
    rebuilt_raw = generate(seed)
    equal = canonical_json(original_raw.to_dict() if hasattr(original_raw, "to_dict") else original_raw) \
        == canonical_json(rebuilt_raw.to_dict())
    rebuilt_norm = normalize_raw(rebuilt_raw)
    reference = run_reference(rebuilt_norm.bundle)
    return {
        "seed": seed,
        "rebuild_equal": equal,
        "rebuilt_event_count": len(rebuilt_norm.bundle.events),
        "rebuilt_task_count": len(rebuilt_norm.bundle.tasks),
        "reference": reference,
    }
