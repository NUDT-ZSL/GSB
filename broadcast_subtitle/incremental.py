from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable

from .model import InsertSlot, Project, Subtitle


@dataclass(frozen=True)
class ScheduleState:
    active_version: str
    inserts: tuple[InsertSlot, ...]

    def active_inserts(self) -> tuple[InsertSlot, ...]:
        return tuple(
            sorted(
                (insert for insert in self.inserts if insert.active),
                key=lambda insert: (insert.start_ms, insert.id),
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_version": self.active_version,
            "inserts": [insert.to_dict() for insert in self.active_inserts()],
        }


@dataclass(frozen=True)
class ChangeApplication:
    change_id: str
    change_type: str
    state: ScheduleState
    affected_cue_ids: tuple[str, ...]
    changed_window_ms: tuple[int, int] | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "change_type": self.change_type,
            "affected_cue_ids": list(self.affected_cue_ids),
            "changed_window_ms": (
                list(self.changed_window_ms) if self.changed_window_ms else None
            ),
            "reason": self.reason,
            "state": self.state.to_dict(),
        }


def _inserts_from_project(project: Project) -> tuple[InsertSlot, ...]:
    return tuple(project.inserts)


def initial_state(project: Project) -> ScheduleState:
    return ScheduleState(project.active_version, _inserts_from_project(project))


def shift_for_time(time_ms: int, inserts: Iterable[InsertSlot]) -> int:
    return sum(
        insert.duration_ms
        for insert in inserts
        if insert.active and insert.start_ms <= time_ms
    )


def effective_insert_window(
    inserts: Iterable[InsertSlot], insert: InsertSlot
) -> tuple[int, int]:
    """Map an insertion from master time to its actual on-air interval."""

    ordered = sorted(
        (item for item in inserts if item.active),
        key=lambda item: (item.start_ms, item.id),
    )
    key = (insert.start_ms, insert.id)
    prior_duration = sum(
        item.duration_ms
        for item in ordered
        if (item.start_ms, item.id) < key and item.id != insert.id
    )
    start = insert.start_ms + prior_duration
    return start, start + insert.duration_ms


def schedule_interval(
    start_ms: int, end_ms: int, inserts: Iterable[InsertSlot]
) -> tuple[int, int]:
    active = sorted(
        (insert for insert in inserts if insert.active),
        key=lambda insert: (insert.start_ms, insert.id),
    )
    shifted_start = start_ms + sum(
        insert.duration_ms for insert in active if insert.start_ms <= start_ms
    )
    shifted_end = end_ms + sum(
        insert.duration_ms for insert in active if insert.start_ms < end_ms
    )
    return shifted_start, shifted_end


def scheduled_subtitles(
    project: Project,
    state: ScheduleState,
) -> tuple[Subtitle, ...]:
    if state.active_version not in project.versions:
        raise ValueError(f"unknown active version: {state.active_version}")
    result: list[Subtitle] = []
    for subtitle in project.versions[state.active_version].subtitles:
        start, end = schedule_interval(
            subtitle.start_ms, subtitle.end_ms, state.active_inserts()
        )
        result.append(replace(subtitle, start_ms=start, end_ms=end))
    return tuple(sorted(result, key=lambda cue: (cue.start_ms, cue.id)))


def _subtitle_intervals(
    project: Project, state: ScheduleState
) -> dict[str, tuple[int, int]]:
    return {
        subtitle.id: (subtitle.start_ms, subtitle.end_ms)
        for subtitle in scheduled_subtitles(project, state)
    }


def _overlaps(
    interval: tuple[int, int], window: tuple[int, int]
) -> bool:
    start, end = interval
    window_start, window_end = window
    return start < window_end and end > window_start


def _validate_inserts(inserts: list[InsertSlot]) -> tuple[InsertSlot, ...]:
    active = sorted(
        (insert for insert in inserts if insert.active),
        key=lambda insert: (insert.start_ms, insert.id),
    )
    for previous, current in zip(active, active[1:]):
        if current.start_ms < previous.end_ms:
            raise ValueError(
                f"insert slots {previous.id} and {current.id} overlap"
            )
    return tuple(sorted(inserts, key=lambda insert: (insert.start_ms, insert.id)))


def apply_change(
    project: Project,
    state: ScheduleState,
    change: dict[str, Any],
) -> ChangeApplication:
    change_id = str(change.get("id", "change"))
    change_type = str(change.get("type", ""))
    old_intervals = _subtitle_intervals(project, state)
    new_version = state.active_version
    inserts = list(state.inserts)
    changed_window: tuple[int, int] | None = None
    reason = ""

    if change_type == "insert_add":
        raw = change.get("insert")
        if not isinstance(raw, dict):
            raise ValueError(f"{change_id}: insert_add requires an insert object")
        insert = InsertSlot.from_dict(raw)
        if any(existing.id == insert.id for existing in inserts):
            raise ValueError(f"{change_id}: insert {insert.id} already exists")
        inserts.append(insert)
        changed_window = effective_insert_window(inserts, insert)
        reason = f"insert {insert.id} added"
    elif change_type == "insert_remove":
        insert_id = str(change.get("insert_id", ""))
        removed = [insert for insert in inserts if insert.id == insert_id]
        if not removed:
            raise ValueError(f"{change_id}: insert {insert_id} does not exist")
        inserts = [insert for insert in inserts if insert.id != insert_id]
        changed_window = effective_insert_window(inserts, removed[0])
        reason = f"insert {insert_id} removed"
    elif change_type == "insert_modify":
        insert_id = str(change.get("insert_id", ""))
        found = [insert for insert in inserts if insert.id == insert_id]
        if not found:
            raise ValueError(f"{change_id}: insert {insert_id} does not exist")
        old = found[0]
        old_window = effective_insert_window(inserts, old)
        start = int(change.get("start_ms", old.start_ms))
        duration = int(change.get("duration_ms", old.duration_ms))
        label = str(change.get("label", old.label))
        active = bool(change.get("active", old.active))
        replacement = InsertSlot(
            id=old.id,
            start_ms=start,
            duration_ms=duration,
            label=label,
            active=active,
        )
        inserts = [replacement if insert.id == insert_id else insert for insert in inserts]
        new_window = effective_insert_window(inserts, replacement)
        changed_window = (
            min(old_window[0], new_window[0]),
            max(old_window[1], new_window[1]),
        )
        reason = f"insert {insert_id} modified"
    elif change_type == "version_switch":
        new_version = str(change.get("version", ""))
        if new_version not in project.versions:
            raise ValueError(f"{change_id}: unknown version {new_version}")
        reason = f"active version switched from {state.active_version} to {new_version}"
    else:
        raise ValueError(f"{change_id}: unsupported change type {change_type!r}")

    new_state = ScheduleState(new_version, _validate_inserts(inserts))
    new_intervals = _subtitle_intervals(project, new_state)

    affected: set[str] = set()
    if change_type == "version_switch":
        affected.update(old_intervals)
        affected.update(new_intervals)
    else:
        for cue_id, new_interval in new_intervals.items():
            old_interval = old_intervals.get(cue_id)
            if old_interval != new_interval:
                affected.add(cue_id)
            if changed_window and _overlaps(new_interval, changed_window):
                affected.add(cue_id)
            if changed_window and _overlaps(old_interval or new_interval, changed_window):
                affected.add(cue_id)

    # The active view only exposes cues from the selected version.  Cue IDs are
    # stable across language tracks, which makes the affected dependency set
    # language-aware while preserving a stable comparison key.
    visible_ids = set(new_intervals)
    affected &= visible_ids
    return ChangeApplication(
        change_id=change_id,
        change_type=change_type,
        state=new_state,
        affected_cue_ids=tuple(sorted(affected)),
        changed_window_ms=changed_window,
        reason=reason,
    )


def apply_change_sequence(
    project: Project, changes: Iterable[dict[str, Any]]
) -> list[ChangeApplication]:
    state = initial_state(project)
    result: list[ChangeApplication] = []
    for change in changes:
        application = apply_change(project, state, change)
        result.append(application)
        state = application.state
    return result
