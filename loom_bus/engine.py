"""Downtime, task and occupancy state machine."""

from __future__ import annotations

import json
import os
import resource
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .input import (
    load_looms,
    load_subscriptions,
    read_compact_record,
    stream_sorted_events,
)
from .report import ChannelWriter, jstr, json_line, write_json, write_jsonl
from .schema import (
    EVENT_BEAM_CHANGE,
    EVENT_MAINTENANCE_COMPLETE,
    EVENT_MAINTENANCE_START,
    EVENT_MACHINE_STOP,
    EVENT_TASK_CANCEL,
    EVENT_TASK_COMPLETE,
    EVENT_TASK_ISSUE,
    EVENT_TASK_RESUME,
    EVENT_TASK_SUSPEND,
    EVENT_WARP_BREAK,
    EVENT_WEFT_BREAK,
    STOP_OPEN_TYPES,
    CanonicalEvent,
    LoomConfig,
    Subscription,
)
from .storage import HandoverStore


def _rss_mib() -> float:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB.  The fallback keeps the metric sane on macOS where
    # ru_maxrss is bytes.
    return float(value) / 1024.0 if value > 1024 * 1024 else float(value) / 1024.0


class TaskState:
    __slots__ = (
        "task_id",
        "loom_id",
        "status",
        "axis_id",
        "position",
        "issue_time",
        "suspend_time",
        "cancel_time",
        "stop_id",
        "seen_ops",
    )

    def __init__(
        self,
        task_id: str,
        loom_id: str,
        status: str,
        axis_id: str = "",
        position: str = "",
        issue_time: int = 0,
        stop_id: str = "",
    ) -> None:
        self.task_id = task_id
        self.loom_id = loom_id
        self.status = status
        self.axis_id = axis_id
        self.position = position
        self.issue_time = issue_time
        self.suspend_time = 0
        self.cancel_time = 0
        self.stop_id = stop_id
        self.seen_ops: set[str] = set()

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "loom_id": self.loom_id,
            "status": self.status,
            "axis_id": self.axis_id,
            "position": self.position,
            "issue_time": self.issue_time,
            "suspend_time": self.suspend_time,
            "cancel_time": self.cancel_time,
            "stop_id": self.stop_id,
        }

    @classmethod
    def from_dict(cls, row: Mapping[str, Any]) -> "TaskState":
        task = cls(
            task_id=str(row["task_id"]),
            loom_id=str(row["loom_id"]),
            status=str(row["status"]),
            axis_id=str(row.get("axis_id", "")),
            position=str(row.get("position", "")),
            issue_time=int(row.get("issue_time") or 0),
            stop_id=str(row.get("stop_id", "")),
        )
        task.suspend_time = int(row.get("suspend_time") or 0)
        task.cancel_time = int(row.get("cancel_time") or 0)
        return task


class OccupancyState:
    __slots__ = (
        "axis_id",
        "loom_id",
        "position",
        "task_id",
        "stop_id",
        "since_time",
        "source",
    )

    def __init__(
        self,
        axis_id: str,
        loom_id: str,
        position: str = "",
        task_id: str = "",
        stop_id: str = "",
        since_time: int = 0,
        source: str = "ledger",
    ) -> None:
        self.axis_id = axis_id
        self.loom_id = loom_id
        self.position = position
        self.task_id = task_id
        self.stop_id = stop_id
        self.since_time = since_time
        self.source = source

    def to_dict(self) -> dict[str, Any]:
        return {
            "axis_id": self.axis_id,
            "loom_id": self.loom_id,
            "position": self.position,
            "task_id": self.task_id,
            "stop_id": self.stop_id,
            "since_time": self.since_time,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, row: Mapping[str, Any]) -> "OccupancyState":
        return cls(
            axis_id=str(row["axis_id"]),
            loom_id=str(row["loom_id"]),
            position=str(row.get("position", "")),
            task_id=str(row.get("task_id", "")),
            stop_id=str(row.get("stop_id", "")),
            since_time=int(row.get("since_time") or 0),
            source=str(row.get("source", "checkpoint")),
        )


class StopState:
    __slots__ = (
        "stop_id",
        "loom_id",
        "sequence",
        "start_time",
        "end_time",
        "status",
        "step",
        "fault_types",
        "reports",
        "report_keys",
        "fault_keys",
        "completion_event_ids",
        "completion_keys",
        "in_flight_at_start",
        "suspended_tasks",
        "cancelled_tasks",
        "completed_tasks",
        "released_occupancy",
        "steps",
        "held_axes",
    )

    def __init__(self, stop_id: str, loom_id: str, sequence: int, start_time: int) -> None:
        self.stop_id = stop_id
        self.loom_id = loom_id
        self.sequence = sequence
        self.start_time = start_time
        self.end_time: int | None = None
        self.status = "open"
        self.step = "fault_reported"
        self.fault_types: list[str] = []
        self.reports: list[dict[str, Any]] = []
        self.report_keys: set[str] = set()
        self.fault_keys: set[str] = set()
        self.completion_event_ids: list[str] = []
        self.completion_keys: set[str] = set()
        self.in_flight_at_start: list[str] = []
        self.suspended_tasks: list[dict[str, Any]] = []
        self.cancelled_tasks: list[dict[str, Any]] = []
        self.completed_tasks: list[dict[str, Any]] = []
        self.released_occupancy: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.held_axes: set[str] = set()

    def add_step(self, step: str, at_time: int, event_id: str = "") -> None:
        self.step = step
        self.steps.append({"step": step, "at_time": at_time, "event_id": event_id})

    def to_dict(self) -> dict[str, Any]:
        return {
            "stop_id": self.stop_id,
            "loom_id": self.loom_id,
            "sequence": self.sequence,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "status": self.status,
            "step": self.step,
            "state": "released" if self.status == "completed" else "occupying",
            "fault_types": list(self.fault_types),
            "reports": list(self.reports),
            "completion_event_ids": list(self.completion_event_ids),
            "in_flight_at_start": list(self.in_flight_at_start),
            "suspended_tasks": list(self.suspended_tasks),
            "cancelled_tasks": list(self.cancelled_tasks),
            "completed_tasks": list(self.completed_tasks),
            "released_occupancy": list(self.released_occupancy),
            "steps": list(self.steps),
            "held_axes": sorted(self.held_axes),
            "duplicate_report_count": max(0, len(self.reports) - len(set(self.fault_types))),
        }

    @classmethod
    def from_dict(cls, row: Mapping[str, Any]) -> "StopState":
        stop = cls(
            stop_id=str(row["stop_id"]),
            loom_id=str(row["loom_id"]),
            sequence=int(row.get("sequence") or 0),
            start_time=int(row.get("start_time") or 0),
        )
        stop.end_time = int(row["end_time"]) if row.get("end_time") is not None else None
        stop.status = str(row.get("status", "open"))
        stop.step = str(row.get("step", "fault_reported"))
        stop.fault_types = list(row.get("fault_types", []))
        stop.reports = list(row.get("reports", []))
        stop.report_keys = {
            str(item) for item in (row.get("report_keys") or [])
        }
        if not stop.report_keys:
            for report in stop.reports:
                for key in ("event_id", "dedup_key"):
                    value = str(report.get(key, ""))
                    if value:
                        stop.report_keys.add(value)
        stop.fault_keys = {str(item) for item in (row.get("fault_keys") or [])}
        if not stop.fault_keys:
            for report in stop.reports:
                value = str(report.get("fault_key", ""))
                if value:
                    stop.fault_keys.add(value)
        stop.completion_event_ids = list(row.get("completion_event_ids", []))
        stop.completion_keys = {str(item) for item in (row.get("completion_keys") or [])}
        if not stop.completion_keys:
            stop.completion_keys = set(stop.completion_event_ids)
        stop.in_flight_at_start = list(row.get("in_flight_at_start", []))
        stop.suspended_tasks = list(row.get("suspended_tasks", []))
        stop.cancelled_tasks = list(row.get("cancelled_tasks", []))
        stop.completed_tasks = list(row.get("completed_tasks", []))
        stop.released_occupancy = list(row.get("released_occupancy", []))
        stop.steps = list(row.get("steps", []))
        stop.held_axes = {str(item) for item in row.get("held_axes", [])}
        return stop


class LoomState:
    __slots__ = ("config", "state", "current_stop_id", "active")

    def __init__(self, config: LoomConfig) -> None:
        self.config = config
        self.state = "idle"
        self.current_stop_id = ""
        self.active: dict[str, TaskState] = {}

    @property
    def loom_id(self) -> str:
        return self.config.loom_id

    @property
    def variety(self) -> str:
        return self.config.variety

    @property
    def number(self) -> int:
        return self.config.number

    def to_dict(self, active_count: int = 0, suspended_count: int = 0, occupancy_count: int = 0) -> dict[str, Any]:
        return {
            "loom_id": self.loom_id,
            "variety": self.variety,
            "state": self.state,
            "current_stop_id": self.current_stop_id,
            "active_task_count": active_count,
            "suspended_task_count": suspended_count,
            "occupancy_count": occupancy_count,
        }


@dataclass(slots=True)
class RunConfig:
    loom_file: str | Path
    subscription_file: str | Path
    event_files: Sequence[str | Path]
    output_dir: str | Path
    state_db: str | Path | None = None
    chunk_bytes: int = 48 * 1024 * 1024
    merge_grace: int = 10_000
    retention: int = 12_000
    checkpoint_every: int = 250_000
    resume: bool = False
    progress: bool = False


@dataclass(slots=True)
class RunResult:
    metrics: dict[str, Any]
    summary: dict[str, Any]
    dispositions_path: str
    occupancy_path: str
    manifest_path: str
    handover_path: str
    state_db_path: str


class WeaveEngine:
    def __init__(
        self,
        looms: Sequence[LoomConfig],
        subscriptions: Sequence[Subscription],
        *,
        output_dir: str | Path,
        store: HandoverStore,
        merge_grace: int = 10_000,
        resume_state: Mapping[str, Any] | None = None,
    ) -> None:
        self.looms: dict[str, LoomState] = {}
        for config in looms:
            self.looms[config.loom_id] = LoomState(config)
        self.store = store
        self.merge_grace = int(merge_grace)
        self.channels = ChannelWriter(
            output_dir, subscriptions, resume_state=resume_state
        )
        self._change_path = Path(output_dir) / "occupancy_changes.jsonl"
        self.changes_total = 0
        changes_state = (resume_state or {}).get("changes", {})
        if changes_state:
            offset = int(changes_state.get("offset", 0))
            if self._change_path.exists():
                if self._change_path.stat().st_size < offset:
                    offset = 0
                with open(self._change_path, "r+b") as handle:
                    handle.truncate(offset)
            self.changes_total = int(changes_state.get("count", 0))
        elif self._change_path.exists():
            self._change_path.unlink()
        self._change_handle = open(
            self._change_path, "a", encoding="utf-8", buffering=2 * 1024 * 1024
        )

        self.open_stops: dict[str, StopState] = {}
        self.stops: dict[str, StopState] = {}
        self.fault_key_stops: dict[str, StopState] = {}
        self.recent_stop_by_loom: dict[str, StopState] = {}
        self.stop_sequence = 0
        self.terminal_tasks: set[str] = set()

        self.occupancy_by_axis: dict[str, OccupancyState] = {}
        self.occupancy_by_loom: dict[str, dict[str, OccupancyState]] = {}

        self.dirty_stops: set[str] = set()
        self.pending_changes: list[tuple[Any, ...]] = []

        self.event_count = 0
        self.task_events = 0
        self.fault_events = 0
        self.suspend_count = 0
        self.cancel_count = 0
        self.duplicate_suppressed = 0
        self.cancel_rejected = 0
        self.occupancy_conflicts = 0
        self.released_axis_count = 0

    # ------------------------------------------------------------------
    # Initialization / checkpoint restore
    # ------------------------------------------------------------------
    def initialize_ledger(self, start_time: int = 0) -> None:
        for loom in self.looms.values():
            for axis_id, position in loom.config.initial_axes:
                existing = self.occupancy_by_axis.get(axis_id)
                if existing is not None:
                    if existing.loom_id != loom.loom_id:
                        self.occupancy_conflicts += 1
                    continue
                occupancy = OccupancyState(
                    axis_id=axis_id,
                    loom_id=loom.loom_id,
                    position=position,
                    since_time=start_time,
                    source="ledger",
                )
                self._insert_occupancy(occupancy)

    def restore(self) -> None:
        for row in self.store.load_looms():
            loom = self.looms.get(str(row.get("loom_id", "")))
            if loom is not None:
                loom.state = str(row.get("state", "idle"))
                loom.current_stop_id = str(row.get("current_stop_id", ""))
            elif row.get("loom_id"):
                config = LoomConfig(
                    loom_id=str(row["loom_id"]), variety=str(row.get("variety", ""))
                )
                self.looms[config.loom_id] = LoomState(config)

        for row in self.store.load_stops():
            stop = StopState.from_dict(row)
            self.stops[stop.stop_id] = stop
            self.stop_sequence = max(self.stop_sequence, stop.sequence)
            for fault_key in stop.fault_keys:
                self.fault_key_stops[fault_key] = stop
            if stop.status == "completed":
                self.recent_stop_by_loom[stop.loom_id] = stop
            else:
                self.open_stops[stop.loom_id] = stop
            for item in stop.cancelled_tasks:
                self.terminal_tasks.add(str(item.get("task_id", "")))
            for item in stop.completed_tasks:
                self.terminal_tasks.add(str(item.get("task_id", "")))

        for row in self.store.load_tasks():
            task = TaskState.from_dict(row)
            if task.task_id in self.terminal_tasks:
                continue
            loom = self.looms.get(task.loom_id)
            if loom is not None:
                loom.active[task.task_id] = task

        for row in self.store.load_occupancy():
            occupancy = OccupancyState.from_dict(row)
            self._insert_occupancy(occupancy)

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    def _loom_for_event(self, event: CanonicalEvent) -> LoomState | None:
        loom_id = event.loom_id
        if not loom_id:
            return None
        loom = self.looms.get(loom_id)
        if loom is None:
            config = LoomConfig(loom_id=loom_id, variety=event.variety)
            loom = LoomState(config)
            self.looms[loom_id] = loom
        return loom

    def _effective_event(self, event: CanonicalEvent, loom: LoomState) -> CanonicalEvent:
        if event.variety or not loom.variety:
            return event
        values = list(event.values)
        values[9] = loom.variety
        return CanonicalEvent(event.time, tuple(values))

    def _axis_for_event(self, event: CanonicalEvent, loom: LoomState) -> str:
        if event.axis_id:
            return event.axis_id
        if event.position:
            return loom.config.position_axes.get(event.position, "")
        return ""

    def _task_op_key(self, event: CanonicalEvent) -> str:
        return f"{event.event_id}|{event.dedup_key}"

    def _insert_occupancy(self, occupancy: OccupancyState) -> None:
        self.occupancy_by_axis[occupancy.axis_id] = occupancy
        self.occupancy_by_loom.setdefault(occupancy.loom_id, {})[
            occupancy.axis_id
        ] = occupancy

    def _change(
        self,
        *,
        at_time: int,
        action: str,
        event_id: str,
        loom_id: str,
        axis_id: str = "",
        task_id: str = "",
        stop_id: str = "",
        reason: str = "",
        position: str = "",
    ) -> None:
        self._change_handle.write(
            '{"at_time":'
            + str(int(at_time))
            + ',"action":'
            + jstr(action)
            + ',"event_id":'
            + jstr(event_id)
            + ',"loom_id":'
            + jstr(loom_id)
            + ',"axis_id":'
            + jstr(axis_id)
            + ',"task_id":'
            + jstr(task_id)
            + ',"stop_id":'
            + jstr(stop_id)
            + ',"reason":'
            + jstr(reason)
            + ',"position":'
            + jstr(position)
            + "}\n"
        )
        self.changes_total += 1

    def _mark_stop(self, stop: StopState) -> None:
        self.dirty_stops.add(stop.stop_id)

    def _suspend_task(
        self, task: TaskState, at_time: int, event_id: str, stop: StopState | None
    ) -> bool:
        if task.status != "active":
            return False
        task.status = "suspended"
        task.suspend_time = int(at_time)
        self.suspend_count += 1
        if stop is not None:
            task.stop_id = stop.stop_id
            if not any(item.get("task_id") == task.task_id for item in stop.suspended_tasks):
                stop.suspended_tasks.append(
                    {
                        "task_id": task.task_id,
                        "at_time": int(at_time),
                        "event_id": event_id,
                        "axis_id": task.axis_id,
                        "position": task.position,
                    }
                )
            self._mark_stop(stop)
        return True

    def _cancel_task(
        self,
        task: TaskState,
        at_time: int,
        event_id: str,
        reason: str,
        stop: StopState | None,
        *,
        release_axis: bool = True,
        force: bool = False,
    ) -> bool:
        if task.task_id in self.terminal_tasks:
            return False
        if reason == "maintenance_complete" and task.status != "suspended":
            return False
        cancelled_axis = task.axis_id
        cancelled_position = task.position
        task.status = "cancelled"
        task.cancel_time = int(at_time)
        task.stop_id = stop.stop_id if stop is not None else task.stop_id
        self.terminal_tasks.add(task.task_id)
        loom = self.looms.get(task.loom_id)
        if loom is not None:
            loom.active.pop(task.task_id, None)
        if release_axis:
            self._release_task_axis(
                task,
                int(at_time),
                event_id,
                reason,
                stop,
                force=force,
            )
        if stop is not None:
            if not any(item.get("task_id") == task.task_id for item in stop.cancelled_tasks):
                stop.cancelled_tasks.append(
                    {
                        "task_id": task.task_id,
                        "at_time": int(at_time),
                        "event_id": event_id,
                        "reason": reason,
                        "axis_id": cancelled_axis,
                        "position": cancelled_position,
                    }
                )
            self._mark_stop(stop)
        self.cancel_count += 1
        return True

    def _release_task_axis(
        self,
        task: TaskState,
        at_time: int,
        event_id: str,
        reason: str,
        stop: StopState | None,
        *,
        force: bool = False,
    ) -> None:
        if not task.axis_id:
            return
        occupancy = self.occupancy_by_axis.get(task.axis_id)
        if (
            occupancy is None
            or occupancy.loom_id != task.loom_id
            or (occupancy.task_id and occupancy.task_id != task.task_id)
        ):
            task.axis_id = ""
            return
        self._release_axis(
            occupancy.axis_id,
            at_time,
            event_id,
            reason,
            stop,
            force=force,
        )
        task.axis_id = ""

    def _release_axis(
        self,
        axis_id: str,
        at_time: int,
        event_id: str,
        reason: str,
        stop: StopState | None,
        *,
        force: bool = False,
    ) -> None:
        occupancy = self.occupancy_by_axis.get(axis_id)
        if occupancy is None:
            return
        open_stop = self.open_stops.get(occupancy.loom_id)
        if (
            not force
            and open_stop is not None
            and occupancy.stop_id == open_stop.stop_id
            and reason != "maintenance_complete"
        ):
            # The task may end while the loom is down, but the maintenance
            # hold keeps the beam accountable until maintenance completion.
            if occupancy.task_id:
                occupancy.task_id = ""
                occupancy.source = "maintenance_hold"
                self._change(
                    at_time=at_time,
                    action="detach_task_hold_stop",
                    event_id=event_id,
                    loom_id=occupancy.loom_id,
                    axis_id=occupancy.axis_id,
                    task_id="",
                    stop_id=occupancy.stop_id,
                    reason=reason,
                    position=occupancy.position,
                )
            return

        self.occupancy_by_axis.pop(axis_id, None)
        loom_axes = self.occupancy_by_loom.get(occupancy.loom_id)
        if loom_axes is not None:
            loom_axes.pop(axis_id, None)
            if not loom_axes:
                self.occupancy_by_loom.pop(occupancy.loom_id, None)
        released = {
            "axis_id": occupancy.axis_id,
            "position": occupancy.position,
            "task_id": occupancy.task_id,
            "loom_id": occupancy.loom_id,
            "at_time": int(at_time),
            "event_id": event_id,
            "reason": reason,
        }
        if stop is not None:
            if not any(
                item.get("axis_id") == axis_id and item.get("at_time") == int(at_time)
                for item in stop.released_occupancy
            ):
                stop.released_occupancy.append(released)
            self._mark_stop(stop)
        self._change(
            at_time=at_time,
            action="release",
            event_id=event_id,
            loom_id=occupancy.loom_id,
            axis_id=occupancy.axis_id,
            task_id=occupancy.task_id,
            stop_id=stop.stop_id if stop is not None else occupancy.stop_id,
            reason=reason,
            position=occupancy.position,
        )
        self.released_axis_count += 1

    def _assign_occupancy(
        self,
        loom: LoomState,
        task: TaskState,
        axis_id: str,
        position: str,
        at_time: int,
        event_id: str,
        stop: StopState | None,
    ) -> None:
        if not axis_id:
            return
        existing = self.occupancy_by_axis.get(axis_id)
        if existing is not None:
            if existing.loom_id == loom.loom_id:
                existing.task_id = task.task_id
                existing.position = position or existing.position
                existing.source = "task"
                if stop is not None:
                    existing.stop_id = stop.stop_id
                    stop.held_axes.add(axis_id)
                    self._mark_stop(stop)
                return
            # A well-formed stream releases an axis before another loom takes
            # it.  If it does not, close the old segment deterministically and
            # leave an explicit conflict in the change journal.
            self.occupancy_conflicts += 1
            old_stop = self.stops.get(existing.stop_id)
            self._release_axis(
                axis_id,
                at_time,
                event_id,
                "reassigned_after_conflict",
                old_stop,
                force=True,
            )

        occupancy = OccupancyState(
            axis_id=axis_id,
            loom_id=loom.loom_id,
            position=position,
            task_id=task.task_id,
            stop_id=stop.stop_id if stop is not None else "",
            since_time=int(at_time),
            source="task",
        )
        self._insert_occupancy(occupancy)
        if stop is not None:
            stop.held_axes.add(axis_id)
            self._mark_stop(stop)
        task.axis_id = axis_id
        task.position = position
        self._change(
            at_time=at_time,
            action="assign",
            event_id=event_id,
            loom_id=loom.loom_id,
            axis_id=axis_id,
            task_id=task.task_id,
            stop_id=stop.stop_id if stop is not None else "",
            reason="task",
            position=position,
        )

    # ------------------------------------------------------------------
    # Stop lifecycle
    # ------------------------------------------------------------------
    def _report_matches_stop(self, stop: StopState, event: CanonicalEvent) -> bool:
        if event.event_id and event.event_id in stop.report_keys:
            return True
        if event.loom_id and event.loom_id != stop.loom_id:
            return False
        if event.fault_key and event.fault_key in stop.fault_keys:
            return True
        if event.dedup_key and event.dedup_key in stop.report_keys:
            return True
        return False

    def _attach_report(self, stop: StopState, event: CanonicalEvent) -> bool:
        duplicate = self._report_matches_stop(stop, event)
        if not duplicate:
            for report in stop.reports:
                if report.get("event_type") == event.event_type and report.get("source_id") == event.source_id:
                    duplicate = True
                    break
        stop.report_keys.add(event.event_id)
        if event.dedup_key:
            stop.report_keys.add(event.dedup_key)
        if event.fault_key:
            stop.fault_keys.add(event.fault_key)
            self.fault_key_stops[event.fault_key] = stop
        if event.event_type not in stop.fault_types:
            stop.fault_types.append(event.event_type)
        stop.reports.append(
            {
                "event_id": event.event_id,
                "source_id": event.source_id,
                "event_type": event.event_type,
                "logical_time": event.time,
                "fault_key": event.fault_key,
                "dedup_key": event.dedup_key,
                "duplicate": duplicate,
            }
        )
        self._mark_stop(stop)
        if duplicate:
            self.duplicate_suppressed += 1
        return not duplicate

    def _matching_closed_stop(self, event: CanonicalEvent) -> StopState | None:
        if event.fault_key and event.fault_key in self.fault_key_stops:
            stop = self.fault_key_stops[event.fault_key]
            if stop.status == "completed":
                return stop
        if event.related_id:
            if event.related_id in self.stops:
                stop = self.stops[event.related_id]
                if stop.status == "completed":
                    return stop
            for stop in self.stops.values():
                if stop.status == "completed" and (
                    event.related_id in stop.report_keys
                    or event.related_id in stop.completion_keys
                ):
                    return stop
        recent = self.recent_stop_by_loom.get(event.loom_id)
        if recent is None or recent.status != "completed":
            return None
        if event.dedup_key and event.dedup_key in recent.report_keys:
            return recent
        if (
            event.event_type in recent.fault_types
            and recent.end_time is not None
            and 0 <= event.time - recent.end_time <= self.merge_grace
        ):
            return recent
        return None

    def _open_stop(self, event: CanonicalEvent, loom: LoomState, cause: str) -> StopState:
        self.stop_sequence += 1
        stop = StopState(
            stop_id=f"S{self.stop_sequence:08d}",
            loom_id=loom.loom_id,
            sequence=self.stop_sequence,
            start_time=event.time,
        )
        stop.add_step("fault_reported", event.time, event.event_id)
        self.stops[stop.stop_id] = stop
        self.open_stops[loom.loom_id] = stop
        loom.state = "stopped"
        loom.current_stop_id = stop.stop_id
        self._attach_report(stop, event)
        if cause == EVENT_MAINTENANCE_START:
            stop.add_step("maintenance_in_progress", event.time, event.event_id)

        stop.in_flight_at_start = sorted(
            task.task_id
            for task in loom.active.values()
            if task.status in {"active", "suspended"}
        )
        for task in sorted(
            list(loom.active.values()), key=lambda item: item.task_id
        ):
            if task.status == "active":
                self._suspend_task(task, event.time, event.event_id, stop)
            elif task.status == "suspended" and not any(
                item.get("task_id") == task.task_id for item in stop.suspended_tasks
            ):
                task.stop_id = stop.stop_id
                stop.suspended_tasks.append(
                    {
                        "task_id": task.task_id,
                        "at_time": event.time,
                        "event_id": event.event_id,
                        "axis_id": task.axis_id,
                        "position": task.position,
                    }
                )
        stop.add_step("tasks_suspended", event.time, event.event_id)
        stop.add_step("maintenance_pending", event.time, event.event_id)

        for occupancy in sorted(
            self.occupancy_by_loom.get(loom.loom_id, {}).values(),
            key=lambda item: item.axis_id,
        ):
            occupancy.stop_id = stop.stop_id
            occupancy.source = "maintenance_hold" if not occupancy.task_id else occupancy.source
            stop.held_axes.add(occupancy.axis_id)
        self._mark_stop(stop)
        return stop

    def _complete_stop(self, event: CanonicalEvent, loom: LoomState, stop: StopState) -> None:
        if event.dedup_key and event.dedup_key in stop.completion_keys:
            self.duplicate_suppressed += 1
            return
        if event.event_id in stop.completion_event_ids:
            self.duplicate_suppressed += 1
            return
        stop.completion_event_ids.append(event.event_id)
        stop.completion_keys.add(event.event_id)
        if event.dedup_key:
            stop.completion_keys.add(event.dedup_key)
        stop.end_time = int(event.time)
        stop.add_step("maintenance_completed", event.time, event.event_id)

        # Any task that became active due to an out-of-order/duplicate issue is
        # still inside the same physical downtime.
        for task in sorted(
            list(loom.active.values()), key=lambda item: item.task_id
        ):
            if task.status == "active":
                self._suspend_task(task, event.time, event.event_id, stop)

        for item in list(stop.suspended_tasks):
            task_id = str(item.get("task_id", ""))
            task = loom.active.get(task_id)
            if task is not None and task.status == "suspended":
                self._cancel_task(
                    task,
                    event.time,
                    event.event_id,
                    "maintenance_complete",
                    stop,
                    release_axis=False,
                )

        for occupancy in sorted(
            self.occupancy_by_loom.get(loom.loom_id, {}).values(),
            key=lambda item: item.axis_id,
        ):
            self._release_axis(
                occupancy.axis_id,
                event.time,
                event.event_id,
                "maintenance_complete",
                stop,
                force=True,
            )

        stop.status = "completed"
        stop.add_step("occupancy_released", event.time, event.event_id)
        self.open_stops.pop(loom.loom_id, None)
        self.recent_stop_by_loom[loom.loom_id] = stop
        loom.state = "idle"
        loom.current_stop_id = ""
        for fault_key in stop.fault_keys:
            self.fault_key_stops[fault_key] = stop
        self._mark_stop(stop)

    def _late_completion(self, event: CanonicalEvent, loom: LoomState) -> bool:
        stop = self._matching_closed_stop(event)
        if stop is not None:
            if event.event_id not in stop.completion_event_ids:
                stop.completion_event_ids.append(event.event_id)
                stop.completion_keys.add(event.event_id)
                if event.dedup_key:
                    stop.completion_keys.add(event.dedup_key)
                self._mark_stop(stop)
            self.duplicate_suppressed += 1
            return True

        # A completion without a matching start must never release a later,
        # unrelated stop.  It can only clear orphan occupancy on an idle loom.
        if loom.current_stop_id:
            return False
        released = False
        for occupancy in list(self.occupancy_by_loom.get(loom.loom_id, {}).values()):
            self._release_axis(
                occupancy.axis_id,
                event.time,
                event.event_id,
                "orphan_maintenance_complete",
                None,
                force=True,
            )
            released = True
        if released:
            self._change(
                at_time=event.time,
                action="orphan_completion",
                event_id=event.event_id,
                loom_id=loom.loom_id,
                reason="no_open_stop",
            )
        return True

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------
    def _handle_fault(self, event: CanonicalEvent, loom: LoomState) -> None:
        event_type = event.event_type
        if event_type == EVENT_MAINTENANCE_COMPLETE:
            current = self.open_stops.get(loom.loom_id)
            if current is not None:
                belongs_elsewhere = False
                if event.fault_key and current.fault_keys and event.fault_key not in current.fault_keys:
                    belongs_elsewhere = True
                if event.related_id and current.report_keys and event.related_id not in current.report_keys:
                    belongs_elsewhere = True
                if not belongs_elsewhere:
                    self._complete_stop(event, loom, current)
                    return
            self._late_completion(event, loom)
            return

        current = self.open_stops.get(loom.loom_id)
        if current is not None:
            # A completion/start carrying a key that belongs to another stop
            # must not be folded into the current window.
            if event_type == EVENT_MAINTENANCE_START:
                if not self._attach_report(current, event):
                    return
                current.add_step("maintenance_in_progress", event.time, event.event_id)
                self._mark_stop(current)
            else:
                self._attach_report(current, event)
            return

        closed = self._matching_closed_stop(event)
        if closed is not None and closed.status == "completed":
            self._attach_report(closed, event)
            return

        if event_type in STOP_OPEN_TYPES or event_type == EVENT_MAINTENANCE_START:
            self._open_stop(event, loom, event_type)
        else:
            self._attach_report

    def _handle_task(self, event: CanonicalEvent, loom: LoomState) -> None:
        event_type = event.event_type
        task_id = event.task_id
        if not task_id:
            return
        task = loom.active.get(task_id)
        op_key = self._task_op_key(event)

        if task is None and task_id in self.terminal_tasks:
            self.duplicate_suppressed += 1
            return

        current_stop = self.open_stops.get(loom.loom_id)
        axis_id = self._axis_for_event(event, loom)

        if event_type in (EVENT_TASK_ISSUE, EVENT_BEAM_CHANGE):
            if task is None:
                status = "suspended" if current_stop is not None else "active"
                task = TaskState(
                    task_id=task_id,
                    loom_id=loom.loom_id,
                    status=status,
                    axis_id="",
                    position=event.position,
                    issue_time=event.time,
                    stop_id=current_stop.stop_id if current_stop else "",
                )
                loom.active[task_id] = task
                loom.state = "stopped" if current_stop is not None else "running"
                if current_stop is not None:
                    current_stop.suspended_tasks.append(
                        {
                            "task_id": task_id,
                            "at_time": event.time,
                            "event_id": event.event_id,
                            "axis_id": axis_id,
                            "position": event.position,
                        }
                    )
                    self.suspend_count += 1
                    self._mark_stop(current_stop)
            else:
                if op_key in task.seen_ops:
                    self.duplicate_suppressed += 1
                if event_type == EVENT_BEAM_CHANGE and task.axis_id == axis_id and axis_id:
                    task.seen_ops.add(op_key)
                    return
            task.seen_ops.add(op_key)
            if axis_id and axis_id != task.axis_id:
                if task.axis_id:
                    self._release_task_axis(
                        task,
                        event.time,
                        event.event_id,
                        "beam_change",
                        current_stop,
                    )
                self._assign_occupancy(
                    loom,
                    task,
                    axis_id,
                    event.position,
                    event.time,
                    event.event_id,
                    current_stop,
                )
            elif event.position:
                task.position = event.position
            return

        if task is None:
            if task_id not in self.terminal_tasks:
                self.terminal_tasks.add(task_id)
                self.duplicate_suppressed += 1
            return

        if op_key in task.seen_ops:
            self.duplicate_suppressed += 1
            return
        task.seen_ops.add(op_key)

        if event_type == EVENT_TASK_SUSPEND:
            stop = current_stop or self.stops.get(task.stop_id)
            if self._suspend_task(task, event.time, event.event_id, stop):
                pass
            return

        if event_type == EVENT_TASK_RESUME:
            if task.status == "suspended" and current_stop is None:
                task.status = "active"
                task.suspend_time = 0
                task.stop_id = ""
                loom.state = "running"
            else:
                self.cancel_rejected += 1
            return

        if event_type == EVENT_TASK_COMPLETE:
            completed_axis = task.axis_id
            completed_position = task.position
            task.status = "completed"
            task.stop_id = current_stop.stop_id if current_stop is not None else task.stop_id
            self.terminal_tasks.add(task_id)
            loom.active.pop(task_id, None)
            self._release_task_axis(
                task, event.time, event.event_id, "task_complete", current_stop
            )
            if current_stop is not None:
                current_stop.completed_tasks.append(
                    {
                        "task_id": task_id,
                        "at_time": event.time,
                        "event_id": event.event_id,
                        "axis_id": completed_axis,
                        "position": completed_position,
                    }
                )
                self._mark_stop(current_stop)
            return

        if event_type == EVENT_TASK_CANCEL:
            if current_stop is not None and task.status != "suspended":
                self.cancel_rejected += 1
                return
            self._cancel_task(
                task,
                event.time,
                event.event_id,
                "explicit_cancel" if current_stop is None else "explicit_cancel_during_stop",
                current_stop,
            )

    def process(self, event: CanonicalEvent) -> None:
        self.event_count += 1
        loom = self._loom_for_event(event)
        effective = self._effective_event(event, loom) if loom is not None else event
        self.channels.process(effective, loom.number if loom is not None else None)
        if loom is None:
            return
        if effective.category == "task":
            self.task_events += 1
            self._handle_task(effective, loom)
        elif effective.category == "fault":
            self.fault_events += 1
            self._handle_fault(effective, loom)

    # ------------------------------------------------------------------
    # Checkpoint / final artifacts
    # ------------------------------------------------------------------
    def current_loom_rows(self) -> list[dict[str, Any]]:
        rows = []
        for loom in self.looms.values():
            active_count = sum(1 for task in loom.active.values() if task.status == "active")
            suspended_count = sum(
                1 for task in loom.active.values() if task.status == "suspended"
            )
            occupancy_count = len(self.occupancy_by_loom.get(loom.loom_id, {}))
            rows.append(loom.to_dict(active_count, suspended_count, occupancy_count))
        return rows

    def checkpoint(
        self,
        cursor: bytes,
        cursor_time: int,
        *,
        prune_before: int | None = None,
    ) -> None:
        stop_rows = [self.stops[stop_id].to_dict() for stop_id in sorted(self.dirty_stops)]
        tasks = [
            task.to_dict()
            for loom in self.looms.values()
            for task in loom.active.values()
        ]
        occupancy = [item.to_dict() for item in self.occupancy_by_axis.values()]
        self._change_handle.flush()
        output_state = self.channels.checkpoint_state()
        output_state["changes"] = {
            "offset": self._change_handle.tell(),
            "count": self.changes_total,
        }
        self.store.checkpoint(
            cursor=cursor,
            cursor_time=cursor_time,
            stops=stop_rows,
            looms=self.current_loom_rows(),
            tasks=tasks,
            occupancy=occupancy,
            changes=(),
            output_state=output_state,
            stop_sequence=self.stop_sequence,
            prune_before=prune_before,
        )
        self.dirty_stops.clear()
        self.store.set_meta("event_count", str(self.event_count))
        self.store.set_meta("task_events", str(self.task_events))
        self.store.set_meta("fault_events", str(self.fault_events))
        self.store.connection.commit()

    def disposition_rows(self) -> Iterable[dict[str, Any]]:
        for key in sorted(self.stops, key=lambda s: self.stops[s].sequence):
            yield self.stops[key].to_dict()

    def occupancy_rows(self) -> list[dict[str, Any]]:
        return [
            item.to_dict()
            for item in sorted(
                self.occupancy_by_axis.values(),
                key=lambda item: (item.loom_id, item.axis_id),
            )
        ]

    def final_checks(self) -> dict[str, Any]:
        completed_ids = {
            stop.stop_id for stop in self.stops.values() if stop.status == "completed"
        }
        residual = [
            item
            for item in self.occupancy_by_axis.values()
            if item.stop_id in completed_ids
        ]
        duplicate_cancel_tasks = 0
        cancel_not_suspended = 0
        missing_suspensions = 0
        for stop in self.stops.values():
            cancel_ids = [str(item.get("task_id", "")) for item in stop.cancelled_tasks]
            if len(cancel_ids) != len(set(cancel_ids)):
                duplicate_cancel_tasks += len(cancel_ids) - len(set(cancel_ids))
            suspended_ids = {
                str(item.get("task_id", "")) for item in stop.suspended_tasks
            }
            for item in stop.cancelled_tasks:
                task_id = str(item.get("task_id", ""))
                if task_id not in suspended_ids:
                    cancel_not_suspended += 1
            for task_id in stop.in_flight_at_start:
                if task_id not in suspended_ids and task_id not in {
                    str(item.get("task_id", "")) for item in stop.completed_tasks
                }:
                    missing_suspensions += 1

        duplicate_stops = 0
        seen_windows: set[tuple[str, int]] = set()
        for stop in self.stops.values():
            key = (stop.loom_id, stop.start_time)
            if key in seen_windows:
                duplicate_stops += 1
            seen_windows.add(key)

        pending = [stop for stop in self.stops.values() if stop.status != "completed"]
        return {
            "duplicate_dispositions": duplicate_stops,
            "residual_completed_stop_occupancy": len(residual),
            "duplicate_cancelled_tasks": duplicate_cancel_tasks,
            "cancelled_task_not_previously_suspended": cancel_not_suspended,
            "missing_in_flight_suspensions": missing_suspensions,
            "pending_stops": len(pending),
            "completed_stops": len(self.stops) - len(pending),
            "occupancy_conflicts": self.occupancy_conflicts,
            "cancel_rejected_outside_suspended_state": self.cancel_rejected,
        }

    def close(self) -> None:
        self.channels.close()
        if getattr(self, "_change_handle", None) is not None:
            self._change_handle.close()
            self._change_handle = None


def _default_state_db(output_dir: Path) -> Path:
    return output_dir / "state.db"


def run_pipeline(config: RunConfig) -> RunResult:
    started = time.perf_counter()
    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    state_db = Path(config.state_db) if config.state_db else _default_state_db(output_dir)
    looms = load_looms(config.loom_file)
    subscriptions = load_subscriptions(config.subscription_file)
    phase_times: dict[str, float] = {}
    phase_start = time.perf_counter()

    store = HandoverStore(state_db)
    cursor_state = store.load_cursor() if config.resume else None
    resume_state = store.get_json("output_state", {}) if config.resume else None
    prior_event_count = 0
    prior_task_events = 0
    prior_fault_events = 0
    if config.resume:
        prior_event_count = int(store.get_meta("event_count", "0") or 0)
        prior_task_events = int(store.get_meta("task_events", "0") or 0)
        prior_fault_events = int(store.get_meta("fault_events", "0") or 0)
    if not config.resume:
        store.reset()

    engine = WeaveEngine(
        looms,
        subscriptions,
        output_dir=output_dir,
        store=store,
        merge_grace=config.merge_grace,
        resume_state=resume_state,
    )
    if config.resume and cursor_state is not None:
        engine.restore()
    else:
        engine.initialize_ledger()
    engine.event_count = prior_event_count
    engine.task_events = prior_task_events
    engine.fault_events = prior_fault_events

    sorter, events = stream_sorted_events(
        config.event_files,
        chunk_bytes=config.chunk_bytes,
        temp_dir=output_dir / ".sort",
    )
    phase_times["ingest_and_sort"] = time.perf_counter() - phase_start
    phase_rss = {"after_ingest": _rss_mib()}
    process_start = time.perf_counter()
    cursor_record, cursor_time = cursor_state if cursor_state is not None else (b"", -1)
    processed = 0
    try:
        for record in sorter:
            if cursor_state is not None and record <= cursor_record:
                continue
            timestamp, values = read_compact_record(record)
            event = CanonicalEvent(timestamp, values)
            engine.process(event)
            processed += 1
            if processed % max(1, config.checkpoint_every) == 0:
                engine.checkpoint(record, timestamp)
                if config.progress:
                    elapsed = max(0.001, time.perf_counter() - started)
                    print(
                        f"processed={processed:,} rate={processed / elapsed:,.0f}/s "
                        f"rss={_rss_mib():.1f}MiB",
                        flush=True,
                    )
        last_record = record if processed else cursor_record
        last_time = timestamp if processed else cursor_time
    finally:
        sorter.close()
    phase_times["process_and_deliver"] = time.perf_counter() - process_start
    phase_rss["after_process"] = _rss_mib()
    finalize_start = time.perf_counter()

    # Persist the final state before deriving any artifact.
    final_cursor = locals().get("last_record", cursor_record)
    final_time = locals().get("last_time", cursor_time)
    engine.checkpoint(final_cursor, int(final_time))
    prune_before = max(0, engine.stop_sequence - max(8_000, int(config.retention))) + 1
    if prune_before > 1:
        engine.checkpoint(final_cursor, int(final_time), prune_before=prune_before)
    engine.store.connection.commit()

    dispositions_path = output_dir / "dispositions.jsonl"
    write_jsonl(dispositions_path, engine.disposition_rows())
    occupancy_path = output_dir / "occupancy.json"
    write_json(
        occupancy_path,
        {
            "schema": "loom-occupancy-v1",
            "occupancy": engine.occupancy_rows(),
        },
    )
    handover = engine.store.handover_data()
    from .report import read_jsonl_tail

    handover["recent_occupancy_changes"] = read_jsonl_tail(
        output_dir / "occupancy_changes.jsonl", 10_000
    )
    handover_path = output_dir / "handover.json"
    write_json(handover_path, handover)
    released_axes_path = output_dir / "handover_released_axes.jsonl"
    write_jsonl(released_axes_path, engine.store.iter_released_axes())
    manifest_path = output_dir / "delivery_manifest.json"
    manifest = engine.channels.summary()
    write_json(manifest_path, manifest)

    checks = engine.final_checks()
    elapsed = time.perf_counter() - started
    disposition_elapsed = (
        phase_times.get("ingest_and_sort", 0.0)
        + phase_times.get("process_and_deliver", 0.0)
    )
    peak_rss = _rss_mib()
    event_count = int(engine.store.get_meta("event_count", str(engine.event_count)) or engine.event_count)
    # On a resumed run, the throughput is only meaningful for the current
    # process segment.  Both raw and full-input counters are exposed.
    throughput = (processed / disposition_elapsed) if disposition_elapsed > 0 else 0.0
    end_to_end_throughput = (processed / elapsed) if elapsed > 0 else 0.0
    budget_group = "none"
    if throughput >= 60_000 and peak_rss <= 256:
        budget_group = "A:>=60000eps,<=256MiB"
    elif throughput >= 40_000 and peak_rss <= 160:
        budget_group = "B:>=40000eps,<=160MiB"

    metrics = {
        "schema": "loom-bus-metrics-v1",
        "event_count_processed_this_run": processed,
        "event_count_total": event_count,
        "task_events": engine.task_events,
        "fault_events": engine.fault_events,
        "sort_input_records": sorter.input_records,
        "sort_spilled_runs": sorter.spilled_runs,
        "elapsed_seconds": round(disposition_elapsed, 6),
        "disposition_elapsed_seconds": round(disposition_elapsed, 6),
        "end_to_end_elapsed_seconds": round(elapsed, 6),
        "throughput_events_per_second": round(throughput, 2),
        "end_to_end_events_per_second": round(end_to_end_throughput, 2),
        "peak_rss_mib": round(peak_rss, 3),
        "chunk_bytes": config.chunk_bytes,
        "budget_group": budget_group,
        "checkpoint_every": config.checkpoint_every,
        "retention": config.retention,
        "suspend_count": engine.suspend_count,
        "cancel_count": engine.cancel_count,
        "duplicate_suppressed": engine.duplicate_suppressed,
        "occupancy_changes": engine.changes_total,
        "released_axis_count": engine.released_axis_count,
        **checks,
    }
    summary = {
        "schema": "loom-bus-summary-v1",
        "event_count": event_count,
        "state_db": str(state_db),
        "looms": len(engine.looms),
        "subscriptions": len(subscriptions),
        "dispositions": len(engine.stops),
        "completed_dispositions": checks["completed_stops"],
        "pending_dispositions": checks["pending_stops"],
        "delivery": {
            "total_delivered": manifest["total_delivered"],
            "total_filtered": manifest["total_filtered"],
            "channels": len(manifest["channels"]),
        },
        "invariants": checks,
        "resources": {
            "elapsed_seconds": metrics["elapsed_seconds"],
            "end_to_end_elapsed_seconds": metrics["end_to_end_elapsed_seconds"],
            "throughput_events_per_second": metrics["throughput_events_per_second"],
            "end_to_end_events_per_second": metrics["end_to_end_events_per_second"],
            "peak_rss_mib": metrics["peak_rss_mib"],
            "budget_group": budget_group,
        },
    }
    metrics_path = output_dir / "metrics.json"
    write_json(metrics_path, metrics)
    write_json(output_dir / "summary.json", summary)
    phase_times["finalize"] = time.perf_counter() - finalize_start
    phase_rss["after_finalize"] = _rss_mib()
    metrics["phase_seconds"] = {
        key: round(value, 6) for key, value in phase_times.items()
    }
    metrics["phase_peak_rss_mib"] = {
        key: round(value, 3) for key, value in phase_rss.items()
    }
    write_json(metrics_path, metrics)

    engine.close()
    store.close()
    return RunResult(
        metrics=metrics,
        summary=summary,
        dispositions_path=str(dispositions_path),
        occupancy_path=str(occupancy_path),
        manifest_path=str(manifest_path),
        handover_path=str(handover_path),
        state_db_path=str(state_db),
    )
