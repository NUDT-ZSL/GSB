"""确定性离散逻辑时钟调度器。

调度语义（主引擎，独立重算器见 ``independent_recompute.py``）：

1. 每个事务的 ``lock_order`` 是一条有序加锁链，前一步授予后才发出下一步；
   请求的逻辑时刻取声明的 ``at_ms``，若授予/放行发生在更晚的模拟时刻，
   下一步实际发出时刻为 ``max(声明时刻, 当前逻辑时刻)``。
2. 锁请求与当前持锁冲突时进入 FIFO 等待队列，产出 BLOCKED 判定与对手事务，
   并为每个冲突持锁者建立一条等待边，``since_ms`` 取阻塞事件逻辑时刻。
3. 死锁扫描事件发生在交接单声明的 ``deadlock_detect_at_ms``（缺省为最晚
   锁时刻 + 配置延迟）。扫描时对开放等待边构图、枚举环、按优先级选受害者，
   并在同一逻辑时刻执行回滚：拒绝受害者排队中的锁请求（REJECTED）、
   释放其持锁、按 FIFO 放行等待者。等待边的 ``wait_ms = until_ms - since_ms``
   全部来自事件时间戳之差；逻辑时刻不变则等待为 0，绝不臆造。
4. 事务在最后一把锁授予后调度完成事件，完成时刻为
   ``max(声明 completion.at_ms, 当前时刻)``；committed 释放全部锁并放行队列，
   aborted 走声明中止路径（同样拒绝排队请求并释放锁）。

同一时刻事件的确定性顺序为：锁请求(rank 0) -> 死锁扫描(rank 1) ->
完成(rank 2)，同 rank 按调度序号。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any

from .lockmgr import RowLockManager
from .waitgraph import find_cycles, select_victims

RANK_LOCK_REQUEST = 0
RANK_DEADLOCK_SCAN = 1
RANK_COMPLETION = 2


def resource_key_of(entry: dict[str, Any]) -> str:
    return f"{entry['table']}:{entry['row']}"


@dataclass
class _TxnRuntime:
    txn: dict[str, Any]
    next_index: int = 0
    state: str = "READY"  # READY / BLOCKED / RUNNING / COMMITTED / ABORTED
    blocked_resource: str | None = None
    blocked_since_ms: int | None = None
    granted_resources: list[str] = field(default_factory=list)
    finish_time_ms: int | None = None
    outcome: str | None = None
    abort_reason: str | None = None


def run_simulation(
    manifest: dict[str, Any],
    config: dict[str, Any],
    valid_txns: list[dict[str, Any]],
) -> dict[str, Any]:
    lock_manager = RowLockManager()
    runtimes: dict[str, _TxnRuntime] = {
        str(txn["txn_id"]): _TxnRuntime(txn=txn) for txn in valid_txns
    }
    priorities = {
        str(txn["txn_id"]): int(txn.get("priority", 0)) for txn in valid_txns
    }

    trace_events: list[dict[str, Any]] = []
    lock_verdicts: list[dict[str, Any]] = []
    edge_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    edge_keys: list[tuple[str, str, str]] = []

    heap: list[tuple[Any, ...]] = []
    heap_seq = 0

    def push_event(
        time_ms: int,
        rank: int,
        kind: str,
        txn_id: str | None,
        payload: Any = None,
    ) -> None:
        nonlocal heap_seq
        heapq.heappush(heap, (int(time_ms), rank, heap_seq, kind, txn_id, payload))
        heap_seq += 1

    def log_event(time_ms: int, event_type: str, txn_id: str | None, **detail: Any) -> dict[str, Any]:
        event = {
            "seq": len(trace_events) + 1,
            "time_ms": int(time_ms),
            "type": event_type,
            "txn_id": txn_id,
        }
        event.update(detail)
        trace_events.append(event)
        return event

    def record_verdict(
        time_ms: int,
        txn_id: str,
        resource: str,
        mode: str,
        verdict: str,
        opponent_txn: str | None = None,
        wait_ms: int | None = None,
        reason: str | None = None,
        phase: str | None = None,
    ) -> dict[str, Any]:
        verdict_record = {
            "time_ms": int(time_ms),
            "manifest_id": manifest.get("manifest_id"),
            "txn_id": txn_id,
            "resource": resource,
            "mode": mode,
            "verdict": verdict,
            "opponent_txn": opponent_txn,
            "wait_ms": wait_ms,
            "reason": reason,
            "phase": phase,
        }
        lock_verdicts.append(verdict_record)
        return verdict_record

    def open_wait_edge(waiter: str, blocker: str, resource: str, since_ms: int) -> None:
        key = (waiter, blocker, resource)
        if key not in edge_map:
            edge = {
                "from_txn": waiter,
                "to_txn": blocker,
                "resource": resource,
                "since_ms": int(since_ms),
                "until_ms": None,
                "wait_ms": None,
                "outcome": "OPEN",
            }
            edge_map[key] = edge
            edge_keys.append(key)

    def close_edges(
        waiter: str, resource: str, until_ms: int, outcome: str
    ) -> list[dict[str, Any]]:
        closed: list[dict[str, Any]] = []
        for key in edge_keys:
            edge = edge_map[key]
            if (
                edge["from_txn"] == waiter
                and edge["resource"] == resource
                and edge["until_ms"] is None
            ):
                edge["until_ms"] = int(until_ms)
                edge["wait_ms"] = int(until_ms) - int(edge["since_ms"])
                edge["outcome"] = outcome
                closed.append(edge)
        return closed

    def schedule_next_request(runtime: _TxnRuntime, now_ms: int) -> None:
        txn = runtime.txn
        requests = txn.get("lock_order") or []
        if runtime.next_index < len(requests):
            next_entry = requests[runtime.next_index]
            issue_at = max(int(next_entry["at_ms"]), int(now_ms))
            push_event(
                issue_at,
                RANK_LOCK_REQUEST,
                "LOCK_REQUEST",
                str(txn["txn_id"]),
                {"index": runtime.next_index},
            )
        else:
            completion = txn.get("completion") or {}
            finish_at = max(int(completion.get("at_ms", now_ms)), int(now_ms))
            push_event(
                finish_at,
                RANK_COMPLETION,
                "COMPLETION",
                str(txn["txn_id"]),
                None,
            )

    def grant_and_advance(
        runtime: _TxnRuntime,
        now_ms: int,
        resource: str,
        mode: str,
        wait_ms: int,
    ) -> None:
        txn_id = str(runtime.txn["txn_id"])
        runtime.granted_resources.append(resource)
        runtime.next_index += 1
        runtime.state = "RUNNING"
        runtime.blocked_resource = None
        runtime.blocked_since_ms = None
        log_event(
            now_ms,
            "LOCK_GRANTED",
            txn_id,
            resource=resource,
            mode=mode,
            wait_ms=wait_ms,
        )
        record_verdict(
            now_ms,
            txn_id,
            resource,
            mode,
            "GRANTED",
            wait_ms=wait_ms,
            phase="wait_resolution" if wait_ms and wait_ms > 0 else "issue",
        )
        schedule_next_request(runtime, now_ms)

    def abort_transaction(
        txn_id: str, now_ms: int, reason: str, cycle_id: str | None = None
    ) -> dict[str, Any]:
        runtime = runtimes[txn_id]
        pending_rejected: dict[str, Any] | None = None

        if runtime.state == "BLOCKED" and runtime.blocked_resource is not None:
            request = (runtime.txn.get("lock_order") or [])[runtime.next_index]
            resource = runtime.blocked_resource
            blockers = lock_manager.conflicting_holders(
                resource, request["mode"], txn_id
            )
            opponent = sorted(blocker_txn for blocker_txn, _ in blockers)[0] if blockers else None
            lock_manager.remove_waiter(txn_id)
            close_edges(
                txn_id,
                resource,
                now_ms,
                "VICTIM_ABORTED" if reason == "DEADLOCK_VICTIM" else "TXN_ABORTED",
            )
            log_event(
                now_ms,
                "LOCK_REQUEST_REJECTED",
                txn_id,
                resource=resource,
                mode=request["mode"],
                opponent_txn=opponent,
                reason=reason,
                cycle_id=cycle_id,
            )
            record_verdict(
                now_ms,
                txn_id,
                resource,
                request["mode"],
                "REJECTED",
                opponent_txn=opponent,
                reason=reason,
                phase="pending_request",
            )
            pending_rejected = {
                "resource": resource,
                "mode": request["mode"],
                "opponent_txn": opponent,
            }

        released = lock_manager.remove_holders_of(txn_id)
        for resource in released:
            log_event(
                now_ms,
                "LOCK_RELEASED",
                txn_id,
                resource=resource,
                reason=reason,
                cycle_id=cycle_id,
            )

        runtime.state = "ABORTED"
        runtime.outcome = "aborted"
        runtime.finish_time_ms = now_ms
        runtime.abort_reason = reason

        rollback_writes = [
            {
                "table": write.get("table"),
                "row": write.get("row"),
                "version": write.get("version"),
            }
            for write in runtime.txn.get("writes") or []
        ]
        log_event(
            now_ms,
            "TXN_ABORTED",
            txn_id,
            reason=reason,
            cycle_id=cycle_id,
            released_resources=released,
            rollback_writes=rollback_writes,
        )

        drained_grants: list[dict[str, Any]] = []
        for resource in released:
            for waiter in lock_manager.drain(resource, now_ms):
                waiter_txn = waiter["txn_id"]
                waiter_runtime = runtimes[waiter_txn]
                wait_ms = int(now_ms) - int(waiter["since_ms"])
                close_edges(waiter_txn, resource, now_ms, "GRANTED_AFTER_WAIT")
                grant_and_advance(
                    waiter_runtime, now_ms, resource, waiter["mode"], wait_ms
                )
                drained_grants.append(
                    {"txn_id": waiter_txn, "resource": resource, "wait_ms": wait_ms}
                )

        return {
            "txn_id": txn_id,
            "abort_at_ms": now_ms,
            "reason": reason,
            "cycle_id": cycle_id,
            "released_resources": released,
            "rollback_writes": rollback_writes,
            "pending_rejected": pending_rejected,
            "drained_grants": drained_grants,
        }

    def complete_transaction(txn_id: str, now_ms: int) -> None:
        runtime = runtimes[txn_id]
        if runtime.state in ("COMMITTED", "ABORTED"):
            return
        completion = runtime.txn.get("completion") or {}
        if completion.get("status", "committed") == "aborted":
            abort_transaction(txn_id, now_ms, "DECLARED_ABORT")
            return

        released = lock_manager.remove_holders_of(txn_id)
        for resource in released:
            log_event(
                now_ms, "LOCK_RELEASED", txn_id, resource=resource, reason="commit"
            )
        runtime.state = "COMMITTED"
        runtime.outcome = "committed"
        runtime.finish_time_ms = now_ms
        log_event(
            now_ms,
            "TXN_COMMITTED",
            txn_id,
            commit_at_ms=now_ms,
            released_resources=released,
        )
        for resource in released:
            for waiter in lock_manager.drain(resource, now_ms):
                waiter_txn = waiter["txn_id"]
                waiter_runtime = runtimes[waiter_txn]
                wait_ms = int(now_ms) - int(waiter["since_ms"])
                close_edges(waiter_txn, resource, now_ms, "GRANTED_AFTER_WAIT")
                grant_and_advance(
                    waiter_runtime, now_ms, resource, waiter["mode"], wait_ms
                )

    def run_deadlock_scan(now_ms: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
        open_edges = [edge for edge in edge_map.values() if edge["until_ms"] is None]
        adjacency: dict[str, list[tuple[str, str]]] = {}
        for edge in open_edges:
            adjacency.setdefault(edge["from_txn"], []).append(
                (edge["to_txn"], edge["resource"])
            )
        cycles = find_cycles(adjacency)
        log_event(
            now_ms,
            "DEADLOCK_SCAN",
            None,
            cycle_count=len(cycles),
            open_wait_edges=[
                f"{edge['from_txn']}->{edge['to_txn']}@{edge['resource']}"
                for edge in open_edges
            ],
        )

        selections = select_victims(
            cycles,
            priorities,
            config.get("victim_policy", "lowest_priority_then_txn_id"),
        )
        plan: list[dict[str, Any]] = []
        rollback_set: list[str] = []
        for selection in selections:
            victim = selection["txn_id"]
            if runtimes[victim].state == "ABORTED":
                continue
            info = abort_transaction(
                victim, now_ms, "DEADLOCK_VICTIM", cycle_id=selection["cycle_id"]
            )
            cycle = next(
                cycle for cycle in cycles if cycle["cycle_id"] == selection["cycle_id"]
            )
            plan.append(
                {
                    "cycle_id": selection["cycle_id"],
                    "txn_id": victim,
                    "priority": selection["priority"],
                    "rule": selection["rule"],
                    "cycle_txns": list(cycle["txns"]),
                    "cycle_resources": list(cycle["resources"]),
                    "actions": _rollback_actions(info, cycle),
                    "abort_at_ms": now_ms,
                }
            )
            rollback_set.append(victim)

        return cycles, plan, sorted(set(rollback_set))

    # ---- 初始事件 ----
    for txn in valid_txns:
        txn_id = str(txn["txn_id"])
        requests = txn.get("lock_order") or []
        if requests:
            push_event(
                int(requests[0]["at_ms"]),
                RANK_LOCK_REQUEST,
                "LOCK_REQUEST",
                txn_id,
                {"index": 0},
            )
        else:
            completion = txn.get("completion") or {}
            push_event(
                int(completion.get("at_ms", 0)),
                RANK_COMPLETION,
                "COMPLETION",
                txn_id,
                None,
            )

    all_lock_times = [
        int(entry["at_ms"])
        for txn in valid_txns
        for entry in (txn.get("lock_order") or [])
    ]
    has_locks = bool(all_lock_times)
    detect_at = manifest.get("deadlock_detect_at_ms")
    if detect_at is None:
        delay = int(config.get("deadlock_detect_delay_ms", 10))
        detect_at = (max(all_lock_times) if all_lock_times else 0) + delay
    if has_locks:
        push_event(
            int(detect_at), RANK_DEADLOCK_SCAN, "DEADLOCK_SCAN", None,
            {"detect_at_ms": int(detect_at)},
        )

    # ---- 事件循环 ----
    cycles_out: list[dict[str, Any]] = []
    rollback_plan: list[dict[str, Any]] = []
    rollback_set: list[str] = []
    detection_at_ms: int | None = None
    clock_ms = 0

    while heap:
        time_ms, _rank, _seq, kind, txn_id, payload = heapq.heappop(heap)
        clock_ms = time_ms

        if kind == "LOCK_REQUEST":
            runtime = runtimes[txn_id]
            if runtime.state in ("COMMITTED", "ABORTED"):
                continue
            index = int(payload["index"])
            request = (runtime.txn.get("lock_order") or [])[index]
            resource = resource_key_of(request)
            mode = request["mode"]
            verdict, blockers = lock_manager.acquire(resource, txn_id, mode, time_ms)

            if verdict == "GRANTED":
                log_event(
                    time_ms, "LOCK_GRANTED", txn_id,
                    resource=resource, mode=mode, wait_ms=0, phase="issue",
                )
                record_verdict(
                    time_ms, txn_id, resource, mode, "GRANTED",
                    wait_ms=0, phase="issue",
                )
                runtime.granted_resources.append(resource)
                runtime.next_index += 1
                runtime.state = "RUNNING"
                schedule_next_request(runtime, time_ms)
            else:
                opponent = sorted(blocker_txn for blocker_txn, _ in blockers)[0]
                log_event(
                    time_ms,
                    "LOCK_BLOCKED",
                    txn_id,
                    resource=resource,
                    mode=mode,
                    opponent_txn=opponent,
                    blockers=[blocker_txn for blocker_txn, _ in blockers],
                    since_ms=time_ms,
                )
                record_verdict(
                    time_ms,
                    txn_id,
                    resource,
                    mode,
                    "BLOCKED",
                    opponent_txn=opponent,
                    reason="CONFLICT_WITH_HELD_LOCK",
                    phase="issue",
                )
                runtime.state = "BLOCKED"
                runtime.blocked_resource = resource
                runtime.blocked_since_ms = time_ms
                for blocker_txn, _mode in blockers:
                    open_wait_edge(txn_id, blocker_txn, resource, time_ms)

        elif kind == "DEADLOCK_SCAN":
            detection_at_ms = time_ms
            cycles, plan, rset = run_deadlock_scan(time_ms)
            cycles_out.extend(cycles)
            rollback_plan.extend(plan)
            rollback_set = sorted(set(rollback_set) | set(rset))

        elif kind == "COMPLETION":
            complete_transaction(txn_id, time_ms)

    # 回放结束后仍开放的边（本工具样本中不应出现）：保持 OPEN，不臆造结束时刻。
    wait_edges = [
        dict(edge_map[key])
        for key in sorted(edge_keys, key=lambda k: (k[0], k[1], k[2]))
    ]

    txn_outcomes = []
    for txn in valid_txns:
        txn_id = str(txn["txn_id"])
        runtime = runtimes[txn_id]
        declared = (txn.get("completion") or {}).get("status", "committed")
        if runtime.outcome is not None:
            simulated_status = runtime.outcome
        elif runtime.state == "COMMITTED":
            simulated_status = "committed"
        elif runtime.state == "ABORTED":
            simulated_status = "aborted"
        else:
            simulated_status = runtime.state.lower()
        txn_outcomes.append(
            {
                "txn_id": txn_id,
                "terminal": txn.get("terminal"),
                "priority": int(txn.get("priority", 0)),
                "start_at_ms": txn.get("start_at_ms"),
                "declared_status": declared,
                "simulated_status": simulated_status,
                "committed_at_ms": runtime.finish_time_ms
                if runtime.outcome == "committed"
                else None,
                "aborted_at_ms": runtime.finish_time_ms
                if runtime.outcome == "aborted"
                else None,
                "abort_reason": runtime.abort_reason,
                "granted_resources": list(runtime.granted_resources),
            }
        )

    transaction_plans = _build_transaction_plans(valid_txns, trace_events)

    return {
        "manifest_id": manifest.get("manifest_id"),
        "clock_end_ms": clock_ms,
        "detection_at_ms": detection_at_ms,
        "trace_events": trace_events,
        "lock_verdicts": lock_verdicts,
        "wait_edges": wait_edges,
        "cycles": cycles_out,
        "rollback_plan": rollback_plan,
        "rollback_set": rollback_set,
        "txn_outcomes": txn_outcomes,
        "transaction_plans": transaction_plans,
        "lock_state_final": lock_manager.snapshot(),
    }


def _rollback_actions(info: dict[str, Any], cycle: dict[str, Any]) -> list[str]:
    actions: list[str] = []
    rejected = info.get("pending_rejected")
    if rejected:
        actions.append(
            f"REJECT_LOCK {info['txn_id']} 请求 {rejected['mode']} {rejected['resource']}"
            f"（冲突对手 {rejected['opponent_txn']}）"
        )
    for resource in info.get("released_resources", []):
        actions.append(f"RELEASE_LOCK {info['txn_id']} 释放持有的 {resource}")
    for write in info.get("rollback_writes", []):
        actions.append(
            f"ROLLBACK_WRITE {info['txn_id']} 撤销 {write['table']}:{write['row']}"
            f" 的版本 v{write['version']}"
        )
    for grant in info.get("drained_grants", []):
        actions.append(
            f"WAKE_WAITER {grant['txn_id']} 在 {grant['resource']} 获得锁"
            f"（等待 {grant['wait_ms']}ms）"
        )
    actions.append(
        f"BREAK_CYCLE {cycle['cycle_id']} 回滚 {info['txn_id']} 后环上剩余边"
        f"沿释放顺序放行"
    )
    return actions


def _build_transaction_plans(
    valid_txns: list[dict[str, Any]], trace_events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """按事务汇总可重放计划步骤：声明顺序 + 轨迹中的实际判定时刻。"""
    plans: list[dict[str, Any]] = []
    for txn in valid_txns:
        txn_id = str(txn["txn_id"])
        steps: list[dict[str, Any]] = []
        for index, entry in enumerate(txn.get("lock_order") or []):
            events = [
                event
                for event in trace_events
                if event.get("txn_id") == txn_id
                and event.get("resource") == resource_key_of(entry)
                and event["type"] in ("LOCK_GRANTED", "LOCK_BLOCKED", "LOCK_REQUEST_REJECTED")
            ]
            # 取该资源最早的判定事件（阻塞或授予）
            first = min(events, key=lambda event: event["time_ms"]) if events else None
            steps.append(
                {
                    "step": index + 1,
                    "kind": "lock",
                    "declared_at_ms": int(entry["at_ms"]),
                    "resource": resource_key_of(entry),
                    "mode": entry["mode"],
                    "first_verdict": first["type"] if first else "NOT_REPLAYED",
                    "judged_at_ms": first["time_ms"] if first else None,
                    "opponent_txn": first.get("opponent_txn") if first else None,
                }
            )
        for read in txn.get("reads") or []:
            steps.append(
                {
                    "step": len(steps) + 1,
                    "kind": "read",
                    "read_id": read.get("id"),
                    "declared_at_ms": int(read["at_ms"]),
                    "resource": f"{read['table']}:{read['row']}",
                    "isolation": read.get("isolation", txn.get("isolation")),
                }
            )
        completion = txn.get("completion") or {}
        finish_events = [
            event
            for event in trace_events
            if event.get("txn_id") == txn_id
            and event["type"] in ("TXN_COMMITTED", "TXN_ABORTED")
        ]
        finish = min(finish_events, key=lambda event: event["time_ms"]) if finish_events else None
        steps.append(
            {
                "step": len(steps) + 1,
                "kind": "completion",
                "declared_status": completion.get("status", "committed"),
                "declared_at_ms": completion.get("at_ms"),
                "actual_type": finish["type"] if finish else "NOT_REPLAYED",
                "actual_at_ms": finish["time_ms"] if finish else None,
            }
        )
        plans.append({"txn_id": txn_id, "terminal": txn.get("terminal"), "steps": steps})
    return plans
