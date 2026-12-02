from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .loader import scenario_fingerprint
from .model import ActionDeclaration, Member, Scenario, TrainingEvent


@dataclass
class OverflowResult:
    before: int
    after: int
    extra_rights: int
    threshold: int
    steps: list[dict[str, int]]

    @property
    def formula(self) -> str:
        return (
            "while before > threshold: before = before - threshold; "
            "extra_rights += 1"
        )


def fold_overflow(before: int, threshold: int) -> OverflowResult:
    if threshold <= 0:
        raise ValueError("overflow threshold must be positive")
    after = before
    extra = 0
    steps: list[dict[str, int]] = []
    while after > threshold:
        previous = after
        after -= threshold
        extra += 1
        steps.append(
            {
                "fold_index": extra,
                "before": previous,
                "after": after,
                "threshold": threshold,
            }
        )
    return OverflowResult(
        before=before,
        after=after,
        extra_rights=extra,
        threshold=threshold,
        steps=steps,
    )


@dataclass
class Unit:
    member: Member
    action: ActionDeclaration
    release_at: int
    action_value: int
    source: dict[str, Any]
    overflow: Optional[OverflowResult]
    overflow_id: Optional[str]
    shot_ordinal: int = 1
    extra_rights_total: int = 0
    order_declared_at: int = 0
    deferred_until: int = 0
    locked_at: Optional[int] = None
    canceled: bool = False
    canceled_at: Optional[int] = None
    done: bool = False
    activated: bool = False
    fired_count: int = 0
    tie_lost_count: int = 0
    last_phase_state: Optional[str] = None
    rush_rank: int = 999
    rush_event_ids: list[str] = field(default_factory=list)
    prereq_unit: Optional["Unit"] = None
    declaration_basis: str = ""
    is_extra: bool = False
    origin_time: int = 0

    @property
    def key(self) -> str:
        return f"{self.action.action_id}#{self.shot_ordinal}"

    @property
    def eligible_time(self) -> int:
        return max(self.action_value, self.deferred_until)

    @property
    def aim_start(self) -> int:
        return self.origin_time + self.member.prep_duration

    @property
    def phase_release(self) -> int:
        if self.is_extra:
            return self.release_at
        return self.release_at

    def queue_key(self) -> tuple[Any, ...]:
        return (
            self.action_value,
            self.order_declared_at,
            self.rush_rank,
            self.member.priority,
            self.action.action_id,
            self.shot_ordinal,
        )

    def queue_entry(self, t: Optional[int] = None) -> dict[str, Any]:
        current_remaining = None
        if t is not None:
            current_remaining = max(0, self.release_at - t)
        return {
            "unit_key": self.key,
            "action_id": self.action.action_id,
            "member_id": self.member.member_id,
            "action_value": self.action_value,
            "queue_key": list(self.queue_key()),
            "release_at": self.release_at,
            "locked_at": self.locked_at,
            "deferred_until": self.deferred_until,
            "remaining_action_value": current_remaining,
            "interruptible": self.action.interruptible,
            "prerequisite": self.action.prerequisite,
            "shot_ordinal": self.shot_ordinal,
            "overflow_id": self.overflow_id,
            "source": self.source,
        }


def _phase_state(unit: Unit, t: int) -> str:
    if unit.canceled:
        return "取消"
    if unit.done:
        return "出手"
    if unit.is_extra:
        if t <= unit.origin_time and t < unit.release_at:
            return "准备"
        if t < unit.release_at:
            return "瞄准"
        return "瞄准"
    if t == unit.action.declared_at and unit.shot_ordinal == 1:
        return "准备"
    if t < unit.aim_start:
        return "拉弓"
    if t < unit.release_at:
        return "瞄准"
    return "瞄准"


def _targeted(event: TrainingEvent, unit: Unit) -> bool:
    return event.member_id is None or event.member_id == unit.member.member_id


def run_simulation(scenario: Scenario, version: Optional[int] = None) -> dict[str, Any]:
    if version is None:
        version = scenario.version

    overflow_records: list[dict[str, Any]] = []
    firing_events: list[dict[str, Any]] = []
    tie_decisions: list[dict[str, Any]] = []
    interrupt_decisions: list[dict[str, Any]] = []
    cancellations: list[dict[str, Any]] = []
    queue_diffs: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    rush_declarations: list[dict[str, Any]] = []

    units: list[Unit] = []
    units_by_action: dict[str, Unit] = {}
    diag_keys: set[tuple[Any, ...]] = set()
    overflow_counter = 0
    declaration_counter = 0
    phase_counter = 0

    for action in scenario.actions:
        member = scenario.members.get(action.member_id)
        if member is None:
            continue
        overflow = fold_overflow(
            member.initial_action_value + member.recovery_amount,
            member.overflow_threshold,
        )
        overflow_id: Optional[str] = None
        if overflow.extra_rights > 0:
            overflow_counter += 1
            overflow_id = f"O-{overflow_counter:03d}"
            overflow_records.append(
                {
                    "basis_id": overflow_id,
                    "member_id": member.member_id,
                    "action_id": action.action_id,
                    "declared_at": action.declared_at,
                    "before_action_value": overflow.before,
                    "after_action_value": overflow.after,
                    "overflow_threshold": overflow.threshold,
                    "extra_shot_rights": overflow.extra_rights,
                    "fold_count": len(overflow.steps),
                    "steps": overflow.steps,
                    "formula": overflow.formula,
                }
            )

        deficit = max(0, action.required_action_value - overflow.after)
        calculated_release = (
            action.declared_at
            + member.prep_duration
            + member.aim_duration
            + deficit
        )
        minimum_adjustment = 0
        if calculated_release <= action.declared_at:
            minimum_adjustment = action.declared_at + 1 - calculated_release
            calculated_release = action.declared_at + 1

        declaration_counter += 1
        source = {
            "declared_at": action.declared_at,
            "prep_duration": member.prep_duration,
            "aim_duration": member.aim_duration,
            "required_action_value": action.required_action_value,
            "initial_action_value": member.initial_action_value,
            "recovery_amount": member.recovery_amount,
            "available_before_overflow": overflow.before,
            "folded_available_action_value": overflow.after,
            "deficit_action_value": deficit,
            "minimum_instant_release_adjustment": minimum_adjustment,
            "queue_action_value": calculated_release,
            "formula": (
                "declared_at + prep_duration + aim_duration + "
                "max(0, required - folded(initial + recovery))"
            ),
        }
        unit = Unit(
            member=member,
            action=action,
            release_at=calculated_release,
            action_value=calculated_release,
            source=source,
            overflow=overflow,
            overflow_id=overflow_id,
            extra_rights_total=overflow.extra_rights,
            order_declared_at=action.declared_at,
            prereq_unit=None,
            declaration_basis=f"D-{declaration_counter:03d}",
            origin_time=action.declared_at,
        )
        if not action.interruptible:
            unit.locked_at = action.declared_at
        units.append(unit)
        units_by_action[action.action_id] = unit

    for unit in units:
        if unit.action.prerequisite is not None:
            unit.prereq_unit = units_by_action.get(unit.action.prerequisite)

    rush_events = [event for event in scenario.events if event.event_type == "rush"]
    for event in rush_events:
        for unit in units:
            if (
                event.member_id == unit.member.member_id
                and event.time == unit.release_at
                and event.time >= unit.action.declared_at
            ):
                unit.rush_rank = min(unit.rush_rank, 0)
                unit.rush_event_ids.append(event.event_id)
    for unit in units:
        if unit.action.rush_priority is not None:
            unit.rush_rank = min(unit.rush_rank, unit.action.rush_priority)

    initial_queue = [
        unit.queue_entry(0)
        for unit in sorted(units, key=lambda item: item.queue_key())
    ]

    def add_diag(
        unit: Unit,
        t: int,
        state: str,
        basis_id: str,
        note: str = "",
        action_value: Optional[int] = None,
        remaining: Optional[int] = None,
        round_number: Optional[int] = None,
    ) -> None:
        diag_key = (
            unit.action.action_id,
            unit.shot_ordinal,
            t,
            state,
            basis_id,
        )
        if diag_key in diag_keys:
            return
        diag_keys.add(diag_key)
        if action_value is None:
            action_value = unit.action_value
        if remaining is None:
            remaining = max(0, unit.release_at - t)
        diagnostics.append(
            {
                "_key": diag_key,
                "time": t,
                "round": round_number if round_number is not None else round_no + 1,
                "member_id": unit.member.member_id,
                "action_id": unit.action.action_id,
                "shot_ordinal": unit.shot_ordinal,
                "current_action_value": action_value,
                "remaining_action_value": remaining,
                "state": state,
                "basis_id": basis_id,
                "note": note,
            }
        )

    def record_phase_transition(unit: Unit, t: int) -> None:
        if unit.canceled or unit.done:
            return
        state = _phase_state(unit, t)
        if state != unit.last_phase_state:
            phase_nonlocal = f"P-{unit.action.action_id}"
            add_diag(unit, t, state, phase_nonlocal)
            unit.last_phase_state = state

    def cancel_unit(
        unit: Unit,
        t: int,
        basis_id: str,
        event_id: str,
        reason: str,
        state_before: Optional[str] = None,
        outcome: str = "取消",
        event_note: str = "",
    ) -> dict[str, Any]:
        state_before = state_before or _phase_state(unit, t)
        decision = {
            "basis_id": basis_id,
            "event_id": event_id,
            "time": t,
            "member_id": unit.member.member_id,
            "action_id": unit.action.action_id,
            "unit_key": unit.key,
            "state_before": state_before,
            "action_value": unit.action_value,
            "remaining_action_value": max(0, unit.release_at - t),
            "outcome": outcome,
            "reason": reason,
            "event_note": event_note,
        }
        interrupt_decisions.append(decision)
        if outcome == "取消":
            unit.canceled = True
            unit.canceled_at = t
            unit.done = True
            cancellations.append(dict(decision))
            add_diag(
                unit,
                t,
                "取消",
                basis_id,
                note=reason,
                action_value=unit.action_value,
                remaining=max(0, unit.release_at - t),
            )
        else:
            add_diag(
                unit,
                t,
                state_before,
                basis_id,
                note=reason,
                action_value=unit.action_value,
                remaining=max(0, unit.release_at - t),
            )
        return decision

    def pending_units() -> list[Unit]:
        return [
            unit
            for unit in units
            if unit.activated and not unit.done and not unit.canceled
        ]

    def stop_events_at(t: int) -> list[TrainingEvent]:
        return [
            event
            for event in scenario.events
            if event.event_type == "coach_stop" and event.time == t
        ]

    def rush_events_at(t: int) -> list[TrainingEvent]:
        return [
            event
            for event in scenario.events
            if event.event_type == "rush" and event.time == t
        ]

    stop_counter = 0
    tie_counter = 0
    fire_counter = 0
    queue_counter = 0
    round_no = 0
    activated_declarations: dict[int, list[Unit]] = {}
    for unit in units:
        activated_declarations.setdefault(unit.action.declared_at, []).append(unit)

    event_times = sorted({event.time for event in scenario.events})
    declaration_times = sorted(activated_declarations)
    all_times = sorted(set(event_times) | set(declaration_times) | {unit.release_at for unit in units})
    current_time = (min(all_times) - 1) if all_times else -1
    last_processed_time: Optional[int] = None

    while True:
        candidate_times: list[int] = []
        future_times = [
            scheduled
            for scheduled in all_times
            if scheduled > current_time
        ]
        if future_times:
            candidate_times.append(future_times[0])
        active = pending_units()
        for unit in active:
            if unit.eligible_time > current_time:
                candidate_times.append(unit.eligible_time)
            if not unit.is_extra:
                for boundary in (
                    unit.action.declared_at + 1,
                    unit.aim_start,
                    unit.release_at,
                ):
                    if boundary > current_time:
                        candidate_times.append(boundary)
            else:
                if unit.release_at > current_time:
                    candidate_times.append(unit.release_at)
        if active and any(unit.eligible_time <= current_time for unit in active):
            candidate_times.append(current_time + 1)

        if not candidate_times:
            break
        t = min(candidate_times)
        if last_processed_time is not None and t <= last_processed_time:
            t = last_processed_time + 1
        current_time = t
        last_processed_time = t

        active = pending_units()
        dependency_candidates: list[Unit] = []
        for unit in active:
            if not unit.activated:
                continue
            if unit.prereq_unit is None:
                dependency_candidates.append(unit)
                continue
            if unit.prereq_unit.canceled:
                stop_counter += 1
                cancel_unit(
                    unit,
                    t,
                    basis_id=f"S-{stop_counter:03d}",
                    event_id=f"DEP-{unit.prereq_unit.action.action_id}",
                    reason="前置动作已取消",
                    state_before=_phase_state(unit, t),
                )
                continue
            if unit.prereq_unit.fired_count == 0:
                unit.deferred_until = max(
                    unit.deferred_until,
                    t + 1,
                    unit.prereq_unit.release_at,
                )
                continue
            dependency_candidates.append(unit)

        ready_candidates = [
            unit
            for unit in dependency_candidates
            if unit.eligible_time <= t
        ]

        if ready_candidates:
            winner = min(ready_candidates, key=lambda item: item.queue_key())
            if winner.locked_at is None:
                winner.locked_at = max(winner.release_at, 0)

            if len(ready_candidates) > 1:
                tie_counter += 1
                tie_id = f"T-{tie_counter:03d}"
                ordered = sorted(ready_candidates, key=lambda item: item.queue_key())
                runner_up = ordered[1]
                if winner.action_value < runner_up.action_value:
                    basis = "保留行动值较小者优先"
                elif winner.order_declared_at < runner_up.order_declared_at:
                    basis = "声明时刻较早者优先"
                elif winner.rush_rank < runner_up.rush_rank:
                    basis = "抢射声明优先"
                elif winner.member.priority < runner_up.member.priority:
                    basis = "队员优先级较小者优先"
                else:
                    basis = "声明时刻、动作编号唯一裁决"
                tie_decisions.append(
                    {
                        "basis_id": tie_id,
                        "time": t,
                        "winner": winner.queue_entry(t),
                        "losers": [
                            unit.queue_entry(t)
                            for unit in ordered
                            if unit is not winner
                        ],
                        "candidates": [
                            item.queue_entry(t) for item in ordered
                        ],
                        "basis": basis,
                        "rush_event_ids": sorted(
                            {
                                event_id
                                for unit in ordered
                                for event_id in unit.rush_event_ids
                            }
                        ),
                        "retained_action_value": True,
                    }
                )
                for unit in ordered:
                    if unit is winner:
                        continue
                    unit.tie_lost_count += 1
                    unit.deferred_until = t + 1
                    if unit.locked_at is None:
                        unit.locked_at = max(unit.release_at, 0)
                    add_diag(
                        unit,
                        t,
                        _phase_state(unit, t),
                        tie_id,
                        note=basis,
                    )
            else:
                tie_id = ""

            winner.fired_count += 1
            fire_counter += 1
            round_no += 1
            base_basis = f"F-{fire_counter:03d}"
            shot_kind = "main" if winner.shot_ordinal == 1 else "overflow_extra"
            firing_events.append(
                {
                    "seq": fire_counter,
                    "round": round_no,
                    "time": t,
                    "member_id": winner.member.member_id,
                    "action_id": winner.action.action_id,
                    "unit_key": winner.key,
                    "shot_ordinal": winner.shot_ordinal,
                    "shot_kind": shot_kind,
                    "action_value": winner.action_value,
                    "locked_at": winner.locked_at,
                    "source": winner.source,
                    "overflow_id": winner.overflow_id,
                    "total_shot_rights": winner.extra_rights_total + 1,
                    "basis_id": base_basis,
                    "tie_basis_id": tie_id or None,
                }
            )
            add_diag(
                winner,
                t,
                "出手",
                base_basis if not tie_id else tie_id,
                note=("超额出手权" if shot_kind == "overflow_extra" else ""),
                round_number=round_no,
            )

            winner.done = True
            if winner.shot_ordinal <= winner.extra_rights_total:
                winner.shot_ordinal += 1
                winner.done = False
                winner.is_extra = True
                winner.action_value = t + 1
                winner.release_at = t + 1
                winner.origin_time = t
                winner.order_declared_at = t + 1
                winner.deferred_until = t + 1
                winner.locked_at = t + 1

        # Declarations arrive only after the release phase at the same timestamp.
        for unit in activated_declarations.get(t, []):
            if unit.activated:
                continue
            unit.activated = True
            add_diag(
                unit,
                t,
                "准备",
                unit.declaration_basis,
                note=(
                    f"{unit.overflow_id} 溢出折算"
                    if unit.overflow_id
                    else "按行动值公式入队"
                ),
            )
            unit.last_phase_state = "准备"

        for event in rush_events_at(t):
            rush_declarations.append(
                {
                    "event_id": event.event_id,
                    "time": event.time,
                    "member_id": event.member_id,
                    "note": event.note,
                }
            )

        for event in stop_events_at(t):
            stop_counter += 1
            basis_id = f"S-{stop_counter:03d}"
            queue_counter += 1
            active_before = sorted(pending_units(), key=lambda item: item.queue_key())
            queue_before = [unit.queue_entry(t) for unit in active_before]
            stopped_keys: list[str] = []
            for unit in active_before:
                if not _targeted(event, unit):
                    continue
                state_before = _phase_state(unit, t)
                if not unit.action.interruptible:
                    cancel_unit(
                        unit,
                        t,
                        basis_id=basis_id,
                        event_id=event.event_id,
                        reason="动作处于不可打断帧，保留原出手结果",
                        state_before=state_before,
                        outcome="保留",
                        event_note=event.note,
                    )
                    continue
                if unit.locked_at is not None and unit.locked_at <= t:
                    cancel_unit(
                        unit,
                        t,
                        basis_id=basis_id,
                        event_id=event.event_id,
                        reason="已过出手时刻或已锁定，保留原出手结果",
                        state_before=state_before,
                        outcome="保留",
                        event_note=event.note,
                    )
                    continue
                if state_before in ("拉弓", "瞄准"):
                    cancel_unit(
                        unit,
                        t,
                        basis_id=basis_id,
                        event_id=event.event_id,
                        reason="可打断动作在拉弓/瞄准阶段被教练叫停",
                        state_before=state_before,
                        outcome="取消",
                        event_note=event.note,
                    )
                    stopped_keys.append(unit.key)
                    continue
                cancel_unit(
                    unit,
                    t,
                    basis_id=basis_id,
                    event_id=event.event_id,
                    reason="准备阶段不在拉弓/瞄准可打断窗口，暂不取消",
                    state_before=state_before,
                    outcome="保留",
                    event_note=event.note,
                )

            active_after = sorted(pending_units(), key=lambda item: item.queue_key())
            queue_after = [unit.queue_entry(t) for unit in active_after]
            shared_before = [
                item["unit_key"]
                for item in queue_before
                if item["unit_key"] not in stopped_keys
            ]
            shared_after = [item["unit_key"] for item in queue_after]
            queue_diffs.append(
                {
                    "basis_id": basis_id,
                    "queue_id": f"Q-{queue_counter:03d}",
                    "time": t,
                    "event_id": event.event_id,
                    "event_note": event.note,
                    "before": queue_before,
                    "after": queue_after,
                    "removed": [
                        item["unit_key"]
                        for item in queue_before
                        if item["unit_key"] in stopped_keys
                    ],
                    "reordered": shared_before != shared_after,
                    "retained_action_value": True,
                }
            )

        for unit in pending_units():
            record_phase_transition(unit, t)

        if (
            not pending_units()
            and not any(scheduled > current_time for scheduled in all_times)
        ):
            break

    diagnostics.sort(
        key=lambda item: (
            item["time"],
            item["member_id"],
            item["action_id"],
            item["shot_ordinal"],
            item["state"],
            item["basis_id"],
        )
    )
    for item in diagnostics:
        item.pop("_key", None)

    stats: dict[str, dict[str, Any]] = {}
    for member_id in sorted(scenario.members):
        stats[member_id] = {
            "member_id": member_id,
            "fire_count": 0,
            "cancel_count": 0,
            "tie_loss_count": 0,
            "overflow_count": 0,
            "interrupted_action_values": [],
            "average_interrupted_action_value": 0.0,
        }
    for event in firing_events:
        stats[event["member_id"]]["fire_count"] += 1
    for decision in cancellations:
        entry = stats[decision["member_id"]]
        entry["cancel_count"] += 1
        entry["interrupted_action_values"].append(
            decision["remaining_action_value"]
        )
    for unit in units:
        stats[unit.member.member_id]["tie_loss_count"] += unit.tie_lost_count
        if unit.overflow_id:
            stats[unit.member.member_id]["overflow_count"] += (
                unit.overflow.extra_rights if unit.overflow else 0
            )
    for entry in stats.values():
        values = entry["interrupted_action_values"]
        entry["average_interrupted_action_value"] = (
            round(sum(values) / len(values), 2) if values else 0.0
        )

    pending_at_end = [
        {
            "member_id": unit.member.member_id,
            "action_id": unit.action.action_id,
            "action_value": unit.action_value,
            "deferred_until": unit.deferred_until,
            "state": _phase_state(unit, current_time),
            "prerequisite": unit.action.prerequisite,
        }
        for unit in sorted(pending_units(), key=lambda item: item.queue_key())
    ]

    fingerprint = scenario_fingerprint(scenario)
    return {
        "version": version,
        "seed": scenario.seed,
        "fingerprint": fingerprint,
        "parameter_version": {
            "version": version,
            "seed": scenario.seed,
            "default_overflow_threshold": scenario.default_overflow_threshold,
            "fingerprint": fingerprint,
            "payload": scenario.parameter_payload(),
        },
        "issues": [issue.as_dict() for issue in scenario.issues],
        "initial_queue": initial_queue,
        "overflow_records": overflow_records,
        "firing_events": firing_events,
        "tie_decisions": tie_decisions,
        "interrupt_decisions": interrupt_decisions,
        "cancellations": cancellations,
        "queue_diffs": queue_diffs,
        "rush_declarations": rush_declarations,
        "diagnostics": diagnostics,
        "pending_at_end": pending_at_end,
        "member_stats": stats,
        "end_time": max(
            [event["time"] for event in firing_events]
            + [decision["time"] for decision in interrupt_decisions]
            + [0]
        ),
        "summary": {
            "fire_count": len(firing_events),
            "cancel_count": len(cancellations),
            "tie_count": len(tie_decisions),
            "overflow_record_count": len(overflow_records),
            "queue_diff_count": len(queue_diffs),
            "diagnostic_row_count": len(diagnostics),
        },
    }
