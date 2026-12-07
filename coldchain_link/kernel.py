from __future__ import annotations

from decimal import Decimal
from typing import Any

from .loader import InputBundle
from .queueing import PriorityShapeQueue, QueuedEvent
from .token_bucket import TokenBucket
from .windows import window_for_time


ZERO = Decimal("0")
ONE = Decimal("1")


def _window_brief(moment: Decimal, window_seconds: Decimal) -> dict[str, Any]:
    info = window_for_time(moment, window_seconds)
    return {
        "window_id": str(info["window_id"]),
        "window_number": int(info["window_number"]),
        "start_at": info["start_at"],
        "end_at": info["end_at"],
    }


def run_shaping(
    bundle: InputBundle,
    simulation_end: Decimal | str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Run the deterministic shaping kernel and return all audit accounts."""
    events = sorted(
        bundle.events,
        key=lambda event: (event.sent_at, event.input_index, event.sequence_no),
    )
    if not events:
        raise ValueError("no accepted events to shape")

    if simulation_end is None:
        simulation_end_value = max(event.sent_at for event in events) + Decimal("30")
    else:
        simulation_end_value = (
            simulation_end if isinstance(simulation_end, Decimal) else Decimal(str(simulation_end))
        )
    if simulation_end_value < max(event.sent_at for event in events):
        raise ValueError("simulation_end must not precede the latest event send time")

    bucket = TokenBucket(bundle.configs)
    queue = PriorityShapeQueue()
    accounts: dict[str, dict[str, Any]] = {}
    counters = {"snapshot": 0, "ledger": 0, "drop": 0, "timeout": 0}
    group_peak: dict[str, int] = {}

    result: dict[str, Any] = {
        "run_id": run_id or "RUN-COLDCHAIN",
        "status": "completed",
        "input_dir": str(bundle.input_dir),
        "file_hashes": bundle.file_hashes,
        "raw_event_count": bundle.raw_event_count,
        "accepted_total": len(events),
        "rejected_total": len(bundle.rejections),
        "cabin_distribution_received": bundle.cabin_distribution_received,
        "cabin_distribution_accepted": bundle.cabin_distribution_accepted,
        "priority_distribution_accepted": bundle.priority_distribution_accepted,
        "simulation_end_at": format(simulation_end_value, "f"),
        "config_changes": bucket.change_records,
        "token_ledger": [],
        "queue_snapshots": [],
        "capacity_triggers": [],
        "drop_records": [],
        "timeout_records": [],
        "pressure_observations": [],
        "peak_queue_length": 0,
        "peak_raw_queue_length": 0,
        "group_peak_queue_length": group_peak,
        "warnings": [],
    }

    for event in events:
        accounts[event.event_id] = {
            "event_id": event.event_id,
            "cargo_key": event.cargo_key,
            "cabin_id": event.cabin_id,
            "sequence_no": event.sequence_no,
            "priority": event.priority_label,
            "priority_rank": event.priority_rank,
            "input_index": event.input_index,
            "collected_at": event.collected_at,
            "sent_at": event.sent_at,
            "clock_skew": event.clock_skew,
            "token_cost": event.token_cost,
            "config_version": None,
            "deadline_at": None,
            "enqueued_at": None,
            "dequeued_at": None,
            "bucket_at": None,
            "timeout_at": None,
            "dropped_at": None,
            "actual_dequeue_at": None,
            "window_id": None,
            "disposition_window_id": None,
            "token_status": "PENDING",
            "tokens_before": None,
            "tokens_after": None,
            "tokens_consumed": None,
            "queue_wait_seconds": None,
            "excess_seconds": None,
            "final_status": "ACCEPTED",
            "drop_id": None,
            "timeout_id": None,
            "drop_reason_code": None,
            "drop_reason": None,
        }

    def update_peaks() -> None:
        result["peak_queue_length"] = max(result["peak_queue_length"], len(queue))
        for (cabin_id, priority), count in queue.group_counts().items():
            key = f"{cabin_id}|{priority}"
            group_peak[key] = max(group_peak.get(key, 0), count)

    def log_queue_operation(
        operation: str,
        moment: Decimal,
        event: Any | None,
        before: dict[str, Any],
        after: dict[str, Any],
        extra: dict[str, Any] | None = None,
    ) -> None:
        counters["snapshot"] += 1
        entry: dict[str, Any] = {
            "snapshot_seq": counters["snapshot"],
            "operation": operation,
            "at": format(moment, "f"),
            "event_id": getattr(event, "event_id", None) if event is not None else None,
            "sequence_no": getattr(event, "sequence_no", None) if event is not None else None,
            "before": before,
            "after": after,
        }
        if extra:
            entry.update(extra)
        result["queue_snapshots"].append(entry)

    def window_at(moment: Decimal) -> dict[str, Any]:
        return _window_brief(moment, bucket.config.window_seconds)

    def sweep_timeouts(moment: Decimal, phase: str) -> list[dict[str, Any]]:
        expired = [
            item
            for item in queue.ordered_items()
            if item.deadline_at <= moment
        ]
        expired.sort(
            key=lambda item: (
                item.deadline_at,
                item.event.collected_at,
                item.event.sequence_no,
                item.event.event_id,
            )
        )
        produced: list[dict[str, Any]] = []
        for item in expired:
            event = item.event
            before_state = queue.snapshot(moment, full=True)
            queue.remove(event.event_id)
            after_state = queue.snapshot(moment, full=True)
            counters["timeout"] += 1
            timeout_id = f"TO-{counters['timeout']:04d}"
            excess = moment - item.deadline_at
            wait = moment - item.enqueued_at
            window_info = window_at(moment)
            record = {
                "timeout_id": timeout_id,
                "event_id": event.event_id,
                "cargo_key": event.cargo_key,
                "sequence_no": event.sequence_no,
                "cabin_id": event.cabin_id,
                "priority": event.priority_label,
                "collected_at": format(event.collected_at, "f"),
                "sent_at": format(event.sent_at, "f"),
                "enqueued_at": format(item.enqueued_at, "f"),
                "deadline_at": format(item.deadline_at, "f"),
                "actual_dequeue_at": format(moment, "f"),
                "timeout_at": format(moment, "f"),
                "excess_seconds": format(excess, "f"),
                "queue_wait_seconds": format(wait, "f"),
                "config_version": item.config_version,
                "window_id": window_info["window_id"],
                "phase": phase,
                "queue_state_before": before_state,
                "queue_state_after": after_state,
            }
            result["timeout_records"].append(record)
            produced.append(record)
            account = accounts[event.event_id]
            account.update(
                final_status="TIMEOUT",
                status="TIMEOUT",
                token_status="TIMEOUT_BEFORE_TOKEN_CONSUME",
                timeout_id=timeout_id,
                timeout_at=moment,
                actual_dequeue_at=moment,
                deadline_at=item.deadline_at,
                disposition_window_id=window_info["window_id"],
                excess_seconds=excess,
                queue_wait_seconds=wait,
            )
            log_queue_operation(
                "timeout_remove",
                moment,
                event,
                before_state,
                after_state,
                {"timeout_id": timeout_id, "phase": phase},
            )
            update_peaks()
        return produced

    def dequeue_event(item: QueuedEvent, moment: Decimal) -> dict[str, Any]:
        event = item.event
        before_state = queue.snapshot(moment, full=True)
        tokens_before, tokens_after = bucket.consume(event.token_cost)
        window_info = window_at(moment)
        removed = queue.pop_head()
        if removed.event.event_id != event.event_id:
            raise RuntimeError("scheduler head mismatch during dequeue")
        after_state = queue.snapshot(moment, full=True)
        counters["ledger"] += 1
        ledger_id = f"TL-{counters['ledger']:04d}"
        wait = moment - item.enqueued_at
        ledger = {
            "ledger_id": ledger_id,
            "event_id": event.event_id,
            "cargo_key": event.cargo_key,
            "sequence_no": event.sequence_no,
            "cabin_id": event.cabin_id,
            "priority": event.priority_label,
            "bucket_at": moment,
            "config_version": bucket.config.config_version,
            "token_cost": event.token_cost,
            "tokens_before": tokens_before,
            "tokens_after": tokens_after,
            "tokens_consumed": event.token_cost,
            "window_id": window_info["window_id"],
            "window_start_at": window_info["start_at"],
            "window_end_at": window_info["end_at"],
            "queue_wait_seconds": wait,
        }
        result["token_ledger"].append(ledger)
        account = accounts[event.event_id]
        account.update(
            final_status="SENT",
            status="SENT",
            token_status="CONSUMED",
            config_version=item.config_version,
            deadline_at=item.deadline_at,
            enqueued_at=item.enqueued_at,
            dequeued_at=moment,
            bucket_at=moment,
            actual_dequeue_at=moment,
            window_id=window_info["window_id"],
            disposition_window_id=window_info["window_id"],
            tokens_before=tokens_before,
            tokens_after=tokens_after,
            tokens_consumed=event.token_cost,
            queue_wait_seconds=wait,
        )
        log_queue_operation(
            "dequeue",
            moment,
            event,
            before_state,
            after_state,
            {"ledger_id": ledger_id, "window_id": window_info["window_id"]},
        )
        return ledger

    def drain_immediate(moment: Decimal) -> None:
        while True:
            head = queue.head()
            if head is None:
                return
            if not bucket.affordable(head.event.token_cost):
                return
            dequeue_event(head, moment)

    def process_until(target: Decimal) -> None:
        while True:
            now = bucket.last_at
            if now >= target:
                bucket.roll_to(target)
                sweep_timeouts(target, "clock_target")
                drain_immediate(target)
                return

            sweep_timeouts(now, "clock_advance")
            if len(queue) == 0:
                bucket.roll_to(target)
                return

            head = queue.head()
            assert head is not None
            candidates: list[Decimal] = [target]
            deadlines = [item.deadline_at for item in queue.ordered_items()]
            next_deadline = min(deadlines)
            if next_deadline > now:
                candidates.append(next_deadline)
            token_ready = now + bucket.time_to_afford(head.event.token_cost)
            if token_ready > now:
                candidates.append(token_ready)
            next_boundary = next(
                (config.effective_at for config in bundle.configs if config.effective_at > now),
                None,
            )
            if next_boundary is not None:
                candidates.append(next_boundary)

            next_moment = min(candidates)
            if next_moment <= now:
                if bucket.affordable(head.event.token_cost):
                    dequeue_event(head, now)
                    continue
                next_moment = now + Decimal("0.000001")
            bucket.roll_to(next_moment)
            now = bucket.last_at
            sweep_timeouts(now, "clock_advance")
            if len(queue) == 0:
                continue
            head = queue.head()
            assert head is not None
            if now >= target:
                drain_immediate(target)
                return
            if bucket.affordable(head.event.token_cost):
                dequeue_event(head, now)

    def record_drop(
        moment: Decimal,
        victim: QueuedEvent,
        reason_code: str,
        reason: str,
        trigger_event: Any,
        trigger_kind: str,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        counters["drop"] += 1
        drop_id = f"DROP-{counters['drop']:04d}"
        before_state = queue.snapshot(moment, full=True)
        queue.remove(victim.event.event_id)
        after_state = queue.snapshot(moment, full=True)
        window_info = window_at(moment)
        wait = moment - victim.enqueued_at
        record = {
            "drop_id": drop_id,
            "event_id": victim.event.event_id,
            "cargo_key": victim.event.cargo_key,
            "sequence_no": victim.event.sequence_no,
            "cabin_id": victim.event.cabin_id,
            "priority": victim.event.priority_label,
            "priority_rank": victim.event.priority_rank,
            "collected_at": format(victim.event.collected_at, "f"),
            "sent_at": format(victim.event.sent_at, "f"),
            "enqueued_at": format(victim.enqueued_at, "f"),
            "deadline_at": format(victim.deadline_at, "f"),
            "dropped_at": format(moment, "f"),
            "queue_wait_seconds": format(wait, "f"),
            "reason_code": reason_code,
            "reason": reason,
            "trigger_kind": trigger_kind,
            "trigger_event_id": getattr(trigger_event, "event_id", None),
            "trigger_sequence_no": getattr(trigger_event, "sequence_no", None),
            "config_version": victim.config_version,
            "window_id": window_info["window_id"],
            "token_balance_before_drop": format(bucket.tokens, "f"),
            "queue_length_before": before_state["length"],
            "queue_length_after": after_state["length"],
            "queue_state_before": before_state,
            "queue_state_after": after_state,
        }
        if extra:
            record.update(extra)
        result["drop_records"].append(record)
        account = accounts[victim.event.event_id]
        token_status = (
            "DROPPED_AT_TOKEN_SHORTAGE"
            if reason_code == "token_insufficient"
            else "DROPPED_BEFORE_TOKEN_CONSUME"
        )
        account_update: dict[str, Any] = {
            "final_status": "DROPPED",
            "status": "DROPPED",
            "token_status": token_status,
            "drop_id": drop_id,
            "dropped_at": moment,
            "drop_reason_code": reason_code,
            "drop_reason": reason,
            "disposition_window_id": window_info["window_id"],
            "queue_wait_seconds": wait,
            "deadline_at": victim.deadline_at,
            "config_version": victim.config_version,
        }
        if reason_code == "token_insufficient":
            account_update.update(
                bucket_at=moment,
                window_id=window_info["window_id"],
                tokens_before=bucket.tokens,
                tokens_after=bucket.tokens,
                tokens_consumed=ZERO,
            )
        account.update(account_update)
        log_queue_operation(
            "drop_evict",
            moment,
            victim.event,
            before_state,
            after_state,
            {"drop_id": drop_id, "reason_code": reason_code, "trigger_kind": trigger_kind},
        )
        update_peaks()
        return record

    # Group events with identical ship-send logical time as one arrival burst.
    groups: list[tuple[Decimal, list[Any]]] = []
    for event in events:
        if groups and groups[-1][0] == event.sent_at:
            groups[-1][1].append(event)
        else:
            groups.append((event.sent_at, [event]))

    for group_time, group_events in groups:
        process_until(group_time)
        active_config = bundle.config_at(group_time)
        queue_length_after_enforcement = 0
        token_balance_at_group_start = format(bucket.tokens, "f")

        for incoming in group_events:
            deadline = active_config.deadline_for(incoming.collected_at)
            item = QueuedEvent(
                event=incoming,
                deadline_at=deadline,
                enqueued_at=group_time,
                config_version=active_config.config_version,
            )
            before_state = queue.snapshot(group_time, full=True)
            queue.push(item)
            after_push = queue.snapshot(group_time, full=True)
            result["peak_raw_queue_length"] = max(
                result["peak_raw_queue_length"], len(queue)
            )
            account = accounts[incoming.event_id]
            account.update(
                config_version=active_config.config_version,
                deadline_at=deadline,
                enqueued_at=group_time,
            )
            log_queue_operation(
                "enqueue",
                group_time,
                incoming,
                before_state,
                after_push,
                {"queue_capacity": active_config.queue_capacity},
            )
            update_peaks()

            if len(queue) > active_config.queue_capacity:
                trigger = {
                    "trigger_seq": len(result["capacity_triggers"]) + 1,
                    "at": format(group_time, "f"),
                    "trigger_event_id": incoming.event_id,
                    "trigger_sequence_no": incoming.sequence_no,
                    "trigger_cabin_id": incoming.cabin_id,
                    "trigger_priority": incoming.priority_label,
                    "config_version": active_config.config_version,
                    "queue_capacity": active_config.queue_capacity,
                    "queue_length_after_push": len(queue),
                }
                result["capacity_triggers"].append(trigger)
                victim = queue.victim(group_time)
                reason = (
                    f"queue length {len(queue)} exceeded capacity "
                    f"{active_config.queue_capacity}; selected {victim.event.event_id} "
                    "by low priority/oldest/expired rule"
                )
                record_drop(
                    group_time,
                    victim,
                    "queue_full",
                    reason,
                    incoming,
                    "queue_capacity_limit",
                    {"capacity_trigger_seq": trigger["trigger_seq"]},
                )
            queue_length_after_enforcement = len(queue)

        sweep_timeouts(group_time, "after_arrival_group")
        drain_immediate(group_time)
        head = queue.head()
        if (
            head is not None
            and not bucket.affordable(head.event.token_cost)
            and len(queue) >= active_config.token_shortage_shed_min_queue
        ):
            victim = queue.victim(group_time)
            reason = (
                "token bucket has no immediately consumable token at burst boundary; "
                f"selected {victim.event.event_id} by low priority/oldest/expired rule"
            )
            record_drop(
                group_time,
                victim,
                "token_insufficient",
                reason,
                group_events[-1],
                "token_bucket_shortage",
                {
                    "token_balance": format(bucket.tokens, "f"),
                    "head_event_id": head.event.event_id,
                    "head_sequence_no": head.event.sequence_no,
                    "min_queue_for_shed": active_config.token_shortage_shed_min_queue,
                },
            )

        result["pressure_observations"].append(
            {
                "at": format(group_time, "f"),
                "arrival_count": len(group_events),
                "queue_length_after_enforcement": queue_length_after_enforcement,
                "token_balance_at_group_start": token_balance_at_group_start,
                "queue_length_after_group": len(queue),
                "token_balance_after_drain": format(bucket.tokens, "f"),
                "config_version": bucket.config.config_version,
                "window_id": window_at(group_time)["window_id"],
            }
        )

    process_until(simulation_end_value)
    completion_target = bucket.last_at
    guard = 0
    while len(queue) > 0 and guard < 10000:
        process_until(completion_target + Decimal("10"))
        completion_target = bucket.last_at
        guard += 1

    if len(queue) > 0:
        result["warnings"].append(
            f"{len(queue)} events remained queued after completion drain"
        )
    result["completed_at"] = format(bucket.last_at, "f")
    result["token_bucket_final"] = bucket.snapshot()
    result["config_changes"] = bucket.change_records

    terminal_counts = {"SENT": 0, "DROPPED": 0, "TIMEOUT": 0, "ACCEPTED": 0}
    for account in accounts.values():
        terminal_counts[str(account["final_status"])] = terminal_counts.get(
            str(account["final_status"]), 0
        ) + 1
    result["counts"] = {
        "accepted": len(events),
        "sent": terminal_counts["SENT"],
        "dropped": terminal_counts["DROPPED"],
        "timeout": terminal_counts["TIMEOUT"],
        "unresolved": terminal_counts["ACCEPTED"],
    }
    result["conservation_ok"] = (
        result["counts"]["sent"]
        + result["counts"]["dropped"]
        + result["counts"]["timeout"]
        == len(events)
        and result["counts"]["unresolved"] == 0
    )
    result["total_tokens_consumed"] = sum(
        (row["tokens_consumed"] for row in result["token_ledger"]), ZERO
    )
    result["accounts"] = list(accounts.values())

    from .accounting import build_window_accounts

    result["window_accounts"] = build_window_accounts(result, bundle)
    return result
