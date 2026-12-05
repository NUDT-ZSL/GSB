"""Deterministic two-level HTTP/2 send-window replay and frame scheduler."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

from .errors import (
    E_AUTHORIZATION_VIOLATION,
    E_PROTOCOL_LIMIT,
    E_WINDOW_OVERFLOW,
    fail,
)
from .events import (
    DEFAULT_CONNECTION_WINDOW,
    DEFAULT_INITIAL_STREAM_WINDOW,
    DEFAULT_MAX_FRAME_SIZE,
    DEFAULT_PRIORITY_WEIGHT,
    MAX_FRAME_SIZE_LIMIT,
    MAX_WINDOW_SIZE,
    Event,
)


@dataclass
class StreamState:
    stream_id: int
    send_window: int
    initial_window: int
    priority_weight: int
    priority_depends_on: int = 0
    priority_exclusive: bool = False
    pending: int = 0
    opened_time: int = 0
    opened_seq: int = 0
    closed_time: int | None = None
    closed_seq: int | None = None
    queued_total: int = 0
    sent_total: int = 0
    granted_total: int = 0
    discarded_pending: int = 0

    @property
    def is_open(self) -> bool:
        return self.closed_time is None

    def snapshot(self, connection_window: int) -> dict[str, Any]:
        return {
            "stream_id": self.stream_id,
            "open": self.is_open,
            "send_window": self.send_window,
            "initial_window": self.initial_window,
            "pending": self.pending,
            "priority": {
                "weight": self.priority_weight,
                "depends_on": self.priority_depends_on,
                "exclusive": self.priority_exclusive,
            },
            "sendable_now": min(
                max(connection_window, 0),
                max(self.send_window, 0),
            )
            if self.is_open
            else 0,
            "opened_time": self.opened_time,
            "opened_seq": self.opened_seq,
            "closed_time": self.closed_time,
            "closed_seq": self.closed_seq,
            "queued_total": self.queued_total,
            "sent_total": self.sent_total,
            "granted_total": self.granted_total,
            "discarded_pending": self.discarded_pending,
        }


@dataclass
class ReplayResult:
    events: list[Event]
    event_records: list[dict[str, Any]]
    frame_records: list[dict[str, Any]]
    blocked_schedule_records: list[dict[str, Any]]
    episodes: list[dict[str, Any]]
    window_catalog: dict[str, Any]
    blocking_report: dict[str, Any]
    authorization: dict[str, Any]
    summary: dict[str, Any]
    _streams: dict[int, StreamState] = field(default_factory=dict, repr=False)


class Replay:
    """Apply events and produce a complete, inspectable ledger."""

    def __init__(self, events: Iterable[Event]):
        self.events = list(events)
        self.connection_window = DEFAULT_CONNECTION_WINDOW
        self.connection_granted_total = DEFAULT_CONNECTION_WINDOW
        self.connection_sent_total = 0
        self.initial_stream_window = DEFAULT_INITIAL_STREAM_WINDOW
        self.max_frame_size = DEFAULT_MAX_FRAME_SIZE
        self.streams: dict[int, StreamState] = {}
        self.event_records: list[dict[str, Any]] = []
        self.frame_records: list[dict[str, Any]] = []
        self.blocked_schedule_records: list[dict[str, Any]] = []
        self.episodes: list[dict[str, Any]] = []
        self._active_episodes: dict[int, dict[str, Any]] = {}
        self._connection_consumers: Counter[int] = Counter()
        self._current_time = 0
        self._current_seq = 0
        self._authorization_violations: list[dict[str, Any]] = []
        self._ran = False

    def run(self) -> ReplayResult:
        if self._ran:
            raise RuntimeError("Replay.run() may only be called once")
        self._ran = True

        for event in self.events:
            self._process_event(event)

        self._finalise_open_episodes()
        authorization = self._build_authorization_audit()
        catalog = self._build_window_catalog()
        blocking_report = self._build_blocking_report()
        summary = self._build_summary()
        return ReplayResult(
            events=self.events,
            event_records=self.event_records,
            frame_records=self.frame_records,
            blocked_schedule_records=self.blocked_schedule_records,
            episodes=self.episodes,
            window_catalog=catalog,
            blocking_report=blocking_report,
            authorization=authorization,
            summary=summary,
            _streams=self.streams,
        )

    def _process_event(self, event: Event) -> None:
        self._current_time = event.time
        self._current_seq = event.seq

        connection_before = self.connection_window
        stream_before: int | None = None
        stream_before_pending: int | None = None
        stream_before_priority: int | None = None
        if event.stream_id is not None and event.stream_id in self.streams:
            state = self.streams[event.stream_id]
            stream_before = state.send_window
            stream_before_pending = state.pending
            stream_before_priority = state.priority_weight
        if event.kind == "HEADERS":
            stream_before = 0
            stream_before_pending = 0

        frames_start = len(self.frame_records)
        settings_changes: list[dict[str, Any]] = []
        discarded: dict[str, int] | None = None

        if event.kind == "HEADERS":
            assert event.stream_id is not None
            priority = event.priority
            self.streams[event.stream_id] = StreamState(
                stream_id=event.stream_id,
                send_window=self.initial_stream_window,
                initial_window=self.initial_stream_window,
                priority_weight=(
                    priority.weight if priority is not None else DEFAULT_PRIORITY_WEIGHT
                ),
                priority_depends_on=(
                    priority.depends_on if priority is not None else 0
                ),
                priority_exclusive=(
                    priority.exclusive if priority is not None else False
                ),
                opened_time=event.time,
                opened_seq=event.seq,
                granted_total=self.initial_stream_window,
            )

        elif event.kind == "DATA":
            assert event.stream_id is not None and event.length is not None
            state = self.streams[event.stream_id]
            state.pending += event.length
            state.queued_total += event.length

        elif event.kind == "PRIORITY":
            assert event.stream_id is not None and event.priority is not None
            state = self.streams[event.stream_id]
            state.priority_weight = event.priority.weight
            state.priority_depends_on = event.priority.depends_on
            state.priority_exclusive = event.priority.exclusive

        elif event.kind == "WINDOW_UPDATE":
            assert event.increment is not None
            if event.stream_id == 0:
                if self.connection_window + event.increment > MAX_WINDOW_SIZE:
                    raise fail(
                        E_WINDOW_OVERFLOW,
                        "connection send window would exceed protocol maximum",
                        event_index=len(self.event_records),
                        seq=event.seq,
                    )
                self.connection_window += event.increment
                self.connection_granted_total += event.increment
                self._connection_consumers.clear()
            else:
                state = self.streams[event.stream_id]
                if state.send_window + event.increment > MAX_WINDOW_SIZE:
                    raise fail(
                        E_WINDOW_OVERFLOW,
                        f"stream {state.stream_id} send window would exceed protocol maximum",
                        event_index=len(self.event_records),
                        seq=event.seq,
                    )
                state.send_window += event.increment
                state.granted_total += event.increment

        elif event.kind == "RST_STREAM":
            assert event.stream_id is not None
            state = self.streams[event.stream_id]
            discarded_bytes = state.pending
            state.discarded_pending += discarded_bytes
            state.pending = 0
            state.closed_time = event.time
            state.closed_seq = event.seq
            discarded = {
                "stream_id": state.stream_id,
                "pending_bytes": discarded_bytes,
            }
            self._close_episode(
                state.stream_id,
                end_time=event.time,
                end_seq=event.seq,
                status="rst_stream",
            )

        elif event.kind == "SETTINGS":
            settings_changes = self._apply_settings(event)

        else:  # pragma: no cover - the loader rejects unknown event kinds.
            raise AssertionError(f"unhandled event type: {event.kind}")

        self._schedule(event.seq, event.time)
        blocked = self._build_blocked_entries(event.seq, event.time)
        self._update_episodes(event.seq, event.time, blocked)

        stream_after: int | None = None
        stream_after_pending: int | None = None
        stream_after_priority: int | None = None
        if event.stream_id is not None and event.stream_id in self.streams:
            state = self.streams[event.stream_id]
            stream_after = state.send_window
            stream_after_pending = state.pending
            stream_after_priority = state.priority_weight

        aggregate_level = _aggregate_limiting_level(blocked)
        total_unemitted_frames = sum(item["unemitted_frames"] for item in blocked)
        event_stream_sendable = (
            min(
                max(self.connection_window, 0),
                max(stream_after or 0, 0),
            )
            if event.stream_id is not None
            and event.stream_id in self.streams
            and self.streams[event.stream_id].is_open
            else None
        )

        record: dict[str, Any] = {
            "record_type": "event",
            "seq": event.seq,
            "time": event.time,
            "event_type": event.kind,
            "event": event.to_dict(),
            "source_event": event.seq,
            "source_stream": event.stream_id if event.stream_id is not None else 0,
            "connection": {
                "before": connection_before,
                "after": self.connection_window,
                "delta": self.connection_window - connection_before,
            },
            "stream": (
                {
                    "stream_id": event.stream_id,
                    "before": stream_before,
                    "after": stream_after,
                    "delta": (
                        stream_after - stream_before
                        if stream_after is not None and stream_before is not None
                        else None
                    ),
                    "pending_before": stream_before_pending,
                    "pending_after": stream_after_pending,
                    "priority_before": stream_before_priority,
                    "priority_after": stream_after_priority,
                }
                if event.stream_id is not None
                else None
            ),
            "stream_windows": {
                str(stream_id): state.send_window
                for stream_id, state in sorted(self.streams.items())
            },
            "open_streams": [
                stream_id
                for stream_id, state in sorted(self.streams.items())
                if state.is_open
            ],
            "pending": {
                str(stream_id): state.pending
                for stream_id, state in sorted(self.streams.items())
                if state.is_open
            },
            "sendable_bytes": {
                str(stream_id): (
                    min(
                        max(self.connection_window, 0),
                        max(state.send_window, 0),
                    )
                    if state.is_open
                    else 0
                )
                for stream_id, state in sorted(self.streams.items())
            },
            "event_stream_sendable_bytes": event_stream_sendable,
            "frames": [
                {
                    "frame_index": frame["frame_index"],
                    "stream_id": frame["stream_id"],
                    "length": frame["length"],
                    "max_frame_size": frame["max_frame_size"],
                    "connection_before": frame["connection_before"],
                    "connection_after": frame["connection_after"],
                    "stream_before": frame["stream_before"],
                    "stream_after": frame["stream_after"],
                    "limited_by": frame["limited_by"],
                }
                for frame in self.frame_records[frames_start:]
            ],
            "frame_lengths": [frame["length"] for frame in self.frame_records[frames_start:]],
            "unemitted_frames": total_unemitted_frames,
            "limiting_level": aggregate_level,
            "limiting_levels": sorted(
                {
                    level
                    for item in blocked
                    for level in _levels_for_reason(item["reason"])
                }
            ),
            "blocked_streams": blocked,
            "settings_changes": settings_changes,
            "discarded": discarded,
            "connection_authorization": {
                "sent_total": self.connection_sent_total,
                "granted_total": self.connection_granted_total,
            },
            "authorization": {
                "streams": {
                    str(stream_id): {
                        "sent_total": state.sent_total,
                        "granted_total": state.granted_total,
                    }
                    for stream_id, state in sorted(self.streams.items())
                }
            },
        }
        self.event_records.append(record)

    def _apply_settings(self, event: Event) -> list[dict[str, Any]]:
        changes: list[dict[str, Any]] = []
        new_initial = event.settings.get("initial_window_size")
        new_max_frame = event.settings.get("max_frame_size")

        if new_initial is not None:
            old_initial = self.initial_stream_window
            delta = new_initial - old_initial
            for state in sorted(self.streams.values(), key=lambda item: item.stream_id):
                if not state.is_open:
                    continue
                before = state.send_window
                proposed = before + delta
                clamped_low = proposed < 0
                clamped_high = proposed > MAX_WINDOW_SIZE
                after = max(0, min(MAX_WINDOW_SIZE, proposed))
                applied_delta = after - before
                state.send_window = after
                state.initial_window = new_initial
                if applied_delta > 0:
                    state.granted_total += applied_delta
                changes.append(
                    {
                        "stream_id": state.stream_id,
                        "old_initial_window_size": old_initial,
                        "new_initial_window_size": new_initial,
                        "requested_delta": delta,
                        "before": before,
                        "after": after,
                        "applied_delta": applied_delta,
                        "clamped": clamped_low or clamped_high,
                        "clamp_reason": (
                            "zero_floor"
                            if clamped_low
                            else "protocol_ceiling"
                            if clamped_high
                            else None
                        ),
                    }
                )
            self.initial_stream_window = new_initial

        if new_max_frame is not None:
            if new_max_frame < 16384 or new_max_frame > MAX_FRAME_SIZE_LIMIT:
                raise fail(
                    E_PROTOCOL_LIMIT,
                    "max_frame_size outside the protocol range",
                    event_index=len(self.event_records),
                    seq=event.seq,
                )
            self.max_frame_size = new_max_frame

        return changes

    def _schedule(self, source_event: int, time: int) -> list[dict[str, Any]]:
        emitted: list[dict[str, Any]] = []
        while True:
            eligible = [
                state
                for state in self.streams.values()
                if state.is_open
                and state.pending > 0
                and state.send_window > 0
                and self.connection_window > 0
            ]
            if not eligible:
                break
            eligible.sort(
                key=lambda state: (
                    -state.priority_weight,
                    state.stream_id,
                )
            )
            state = eligible[0]
            frame_length = min(
                state.pending,
                state.send_window,
                self.connection_window,
                self.max_frame_size,
            )
            if frame_length <= 0:  # defensive; eligibility should prevent this.
                break

            connection_before = self.connection_window
            stream_before = state.send_window
            pending_before = state.pending

            limited_by: list[str] = []
            if frame_length == state.pending:
                limited_by.append("payload")
            if frame_length == state.send_window:
                limited_by.append("stream_window")
            if frame_length == self.connection_window:
                limited_by.append("connection_window")
            if frame_length == self.max_frame_size:
                limited_by.append("max_frame_size")

            self.connection_window -= frame_length
            self.connection_sent_total += frame_length
            state.send_window -= frame_length
            state.pending -= frame_length
            state.sent_total += frame_length
            self._connection_consumers[state.stream_id] += frame_length

            if state.sent_total > state.granted_total:
                violation = {
                    "source_event": source_event,
                    "time": time,
                    "stream_id": state.stream_id,
                    "sent_total": state.sent_total,
                    "granted_total": state.granted_total,
                }
                self._authorization_violations.append(violation)
                raise fail(
                    E_AUTHORIZATION_VIOLATION,
                    f"stream {state.stream_id} sent bytes exceed cumulative authorization",
                    seq=source_event,
                )
            if self.connection_sent_total > self.connection_granted_total:
                violation = {
                    "source_event": source_event,
                    "time": time,
                    "stream_id": 0,
                    "sent_total": self.connection_sent_total,
                    "granted_total": self.connection_granted_total,
                }
                self._authorization_violations.append(violation)
                raise fail(
                    E_AUTHORIZATION_VIOLATION,
                    "connection sent bytes exceed cumulative authorization",
                    seq=source_event,
                )

            frame_index = len(self.frame_records)
            frame = {
                "record_type": "frame",
                "frame_index": frame_index,
                "source_event": source_event,
                "source_stream": state.stream_id,
                "stream_id": state.stream_id,
                "time": time,
                "length": frame_length,
                "max_frame_size": self.max_frame_size,
                "priority_weight": state.priority_weight,
                "connection_before": connection_before,
                "connection_after": self.connection_window,
                "stream_before": stream_before,
                "stream_after": state.send_window,
                "pending_before": pending_before,
                "pending_after": state.pending,
                "sendable_before": min(connection_before, stream_before),
                "sendable_after": min(
                    max(self.connection_window, 0),
                    max(state.send_window, 0),
                ),
                "limited_by": limited_by,
                "frame_used_partial_window": (
                    frame_length < min(pending_before, self.max_frame_size)
                ),
            }
            self.frame_records.append(frame)
            emitted.append(frame)
        return emitted

    def _build_blocked_entries(
        self, source_event: int, time: int
    ) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for state in sorted(self.streams.values(), key=lambda item: item.stream_id):
            if not state.is_open or state.pending <= 0:
                continue
            reason = self._blocking_reason(state)
            if reason is None:
                continue
            unemitted_frames = ceil_div(state.pending, self.max_frame_size)
            entry = {
                "stream_id": state.stream_id,
                "time": time,
                "source_event": source_event,
                "reason": reason,
                "limiting_level": (
                    "both"
                    if reason == "both"
                    else "connection"
                    if reason == "connection_window"
                    else "stream"
                ),
                "stream_window": state.send_window,
                "connection_window": self.connection_window,
                "pending": state.pending,
                "unemitted_frames": unemitted_frames,
                "frame_length_if_unblocked": min(
                    state.pending, self.max_frame_size
                ),
                "max_frame_size": self.max_frame_size,
                "priority_weight": state.priority_weight,
                "sendable_now": min(
                    max(self.connection_window, 0),
                    max(state.send_window, 0),
                ),
                "competition_ranking": self._competition_ranking(state.stream_id),
                "connection_consumers": self._connection_consumer_ranking(),
            }
            entry["dominant_competitor"] = self._dominant_competitor(entry)
            entries.append(entry)

            self.blocked_schedule_records.append(
                {
                    "record_type": "blocked",
                    "source_event": source_event,
                    "source_stream": state.stream_id,
                    "stream_id": state.stream_id,
                    "time": time,
                    "reason": reason,
                    "limiting_level": entry["limiting_level"],
                    "frame_length": 0,
                    "max_frame_size": self.max_frame_size,
                    "unemitted_frames": unemitted_frames,
                    "stream_window": state.send_window,
                    "connection_window": self.connection_window,
                    "pending": state.pending,
                    "competition_ranking": entry["competition_ranking"],
                    "connection_consumers": entry["connection_consumers"],
                    "dominant_competitor": entry["dominant_competitor"],
                }
            )
        return entries

    def _blocking_reason(self, state: StreamState) -> str | None:
        if state.pending <= 0 or not state.is_open:
            return None
        stream_blocked = state.send_window <= 0
        connection_blocked = self.connection_window <= 0
        if stream_blocked and connection_blocked:
            return "both"
        if connection_blocked:
            return "connection_window"
        if stream_blocked:
            return "stream_window"
        return None

    def _competition_ranking(self, blocked_stream_id: int) -> list[dict[str, Any]]:
        candidates: list[StreamState] = []
        for state in self.streams.values():
            if (
                state.stream_id != blocked_stream_id
                and state.is_open
                and state.pending > 0
            ):
                candidates.append(state)
        candidates.sort(
            key=lambda state: (
                -state.priority_weight,
                -state.pending,
                state.stream_id,
            )
        )
        return [
            {
                "stream_id": state.stream_id,
                "priority_weight": state.priority_weight,
                "pending": state.pending,
                "stream_window": state.send_window,
                "connection_consumed_since_update": self._connection_consumers[
                    state.stream_id
                ],
            }
            for state in candidates
        ]

    def _connection_consumer_ranking(self) -> list[dict[str, Any]]:
        ranking: list[dict[str, Any]] = []
        for stream_id, consumed in self._connection_consumers.items():
            state = self.streams.get(stream_id)
            if state is None or consumed <= 0:
                continue
            ranking.append(
                {
                    "stream_id": stream_id,
                    "consumed_bytes": consumed,
                    "priority_weight": state.priority_weight,
                    "pending": state.pending,
                    "open": state.is_open,
                }
            )
        ranking.sort(
            key=lambda item: (
                -item["consumed_bytes"],
                -item["priority_weight"],
                item["stream_id"],
            )
        )
        return ranking

    def _dominant_competitor(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        if entry["reason"] not in {"connection_window", "both"}:
            return None
        consumers = [
            item
            for item in entry["connection_consumers"]
            if item["stream_id"] != entry["stream_id"]
        ]
        if consumers:
            return consumers[0]
        competitors = entry["competition_ranking"]
        return competitors[0] if competitors else None

    def _update_episodes(
        self, source_event: int, time: int, blocked: list[dict[str, Any]]
    ) -> None:
        blocked_by_stream = {item["stream_id"]: item for item in blocked}

        for stream_id in list(self._active_episodes):
            state = self.streams.get(stream_id)
            if (
                stream_id not in blocked_by_stream
                or state is None
                or not state.is_open
                or state.pending <= 0
            ):
                status = (
                    "rst_stream"
                    if state is not None and state.closed_time is not None
                    else "drained"
                )
                self._close_episode(
                    stream_id,
                    end_time=time,
                    end_seq=source_event,
                    status=status,
                )

        for entry in blocked:
            stream_id = entry["stream_id"]
            state = self.streams[stream_id]
            episode = self._active_episodes.get(stream_id)
            if episode is None:
                episode = {
                    "episode": len(self.episodes) + 1,
                    "stream_id": stream_id,
                    "start_time": time,
                    "start_seq": source_event,
                    "end_time": None,
                    "end_seq": None,
                    "duration": None,
                    "status": "open",
                    "ongoing_at_end": False,
                    "start_reason": entry["reason"],
                    "reasons": [],
                    "start_stream_window": entry["stream_window"],
                    "start_connection_window": entry["connection_window"],
                    "start_pending": entry["pending"],
                    "final_pending": entry["pending"],
                    "latest_snapshot": entry,
                    "snapshots": [],
                    "competition_ranking_at_start": entry["competition_ranking"],
                    "dominant_competitor_at_start": entry["dominant_competitor"],
                }
                self._active_episodes[stream_id] = episode
                self.episodes.append(episode)
            episode["final_pending"] = state.pending
            if entry["reason"] not in episode["reasons"]:
                episode["reasons"].append(entry["reason"])
            episode["latest_snapshot"] = entry
            episode["snapshots"].append(entry)

    def _close_episode(
        self, stream_id: int, *, end_time: int, end_seq: int, status: str
    ) -> None:
        episode = self._active_episodes.pop(stream_id, None)
        if episode is None:
            return
        episode["end_time"] = end_time
        episode["end_seq"] = end_seq
        episode["duration"] = max(0, end_time - episode["start_time"])
        episode["status"] = status

    def _finalise_open_episodes(self) -> None:
        if not self._active_episodes:
            return
        for stream_id in list(self._active_episodes):
            episode = self._active_episodes[stream_id]
            episode["ongoing_at_end"] = True
            self._close_episode(
                stream_id,
                end_time=self._current_time,
                end_seq=self._current_seq,
                status="still_blocked_at_end",
            )

    def _build_window_catalog(self) -> dict[str, Any]:
        streams = [
            state.snapshot(self.connection_window)
            for _, state in sorted(self.streams.items())
        ]
        timeline = [
            {
                "seq": record["seq"],
                "time": record["time"],
                "event_type": record["event_type"],
                "connection_window": record["connection"]["after"],
                "stream_windows": record["stream_windows"],
                "pending": record["pending"],
                "limiting_level": record["limiting_level"],
            }
            for record in self.event_records
        ]
        return {
            "protocol_limits": {
                "max_window_size": MAX_WINDOW_SIZE,
                "max_frame_size": MAX_FRAME_SIZE_LIMIT,
                "min_max_frame_size": DEFAULT_MAX_FRAME_SIZE,
            },
            "settings": {
                "initial_stream_window_size": self.initial_stream_window,
                "max_frame_size": self.max_frame_size,
            },
            "connection": {
                "send_window": self.connection_window,
                "sent_total": self.connection_sent_total,
                "granted_total": self.connection_granted_total,
                "initial_window": DEFAULT_CONNECTION_WINDOW,
            },
            "streams": streams,
            "timeline": timeline,
        }

    def _build_authorization_audit(self) -> dict[str, Any]:
        per_stream: list[dict[str, Any]] = []
        for stream_id, state in sorted(self.streams.items()):
            per_stream.append(
                {
                    "stream_id": stream_id,
                    "sent_total": state.sent_total,
                    "granted_total": state.granted_total,
                    "within_limit": state.sent_total <= state.granted_total,
                    "closed_at": state.closed_time,
                }
            )
        return {
            "connection": {
                "sent_total": self.connection_sent_total,
                "granted_total": self.connection_granted_total,
                "within_limit": self.connection_sent_total
                <= self.connection_granted_total,
            },
            "streams": per_stream,
            "violations": list(self._authorization_violations),
            "ok": not self._authorization_violations
            and all(item["within_limit"] for item in per_stream)
            and self.connection_sent_total <= self.connection_granted_total,
        }

    def _build_blocking_report(self) -> dict[str, Any]:
        cause_counts: Counter[str] = Counter()
        reasons_by_stream: dict[str, Counter[str]] = {}
        dominant_counts: dict[str, Counter[int]] = {
            "connection_window": Counter(),
            "stream_window": Counter(),
            "both": Counter(),
        }
        competitor_mentions: dict[str, Counter[int]] = {
            "connection_window": Counter(),
            "stream_window": Counter(),
            "both": Counter(),
        }

        for episode in self.episodes:
            cause_counts[episode["start_reason"]] += 1
            key = str(episode["stream_id"])
            reasons_by_stream.setdefault(key, Counter()).update(episode["reasons"])
            dominant = episode.get("dominant_competitor_at_start")
            if dominant is not None:
                dominant_counts[episode["start_reason"]][dominant["stream_id"]] += 1
            for snapshot in episode["snapshots"]:
                for competitor in snapshot["competition_ranking"]:
                    competitor_mentions[snapshot["reason"]][competitor["stream_id"]] += 1

        competition_by_cause: dict[str, Any] = {}
        for reason in ("connection_window", "stream_window", "both"):
            dominant_ranking = _rank_counter(
                dominant_counts[reason], self.streams, self.max_frame_size
            )
            mention_ranking = _rank_counter(
                competitor_mentions[reason], self.streams, self.max_frame_size
            )
            competition_by_cause[reason] = {
                "dominant_competitors": dominant_ranking,
                "competition_mentions": mention_ranking,
            }

        return {
            "cause_counts": dict(sorted(cause_counts.items())),
            "reasons_by_stream": {
                stream_id: dict(sorted(counter.items()))
                for stream_id, counter in sorted(
                    reasons_by_stream.items(), key=lambda item: int(item[0])
                )
            },
            "competition_by_cause": competition_by_cause,
            "episodes": self.episodes,
        }

    def _build_summary(self) -> dict[str, Any]:
        return {
            "event_count": len(self.event_records),
            "frame_count": len(self.frame_records),
            "sent_bytes": sum(frame["length"] for frame in self.frame_records),
            "blocked_event_count": sum(
                1 for record in self.event_records if record["blocked_streams"]
            ),
            "blocked_episode_count": len(self.episodes),
            "open_stream_count": sum(
                1 for state in self.streams.values() if state.is_open
            ),
            "closed_stream_count": sum(
                1 for state in self.streams.values() if not state.is_open
            ),
            "final_connection_window": self.connection_window,
            "final_stream_windows": {
                str(stream_id): state.send_window
                for stream_id, state in sorted(self.streams.items())
            },
            "final_pending": {
                str(stream_id): state.pending
                for stream_id, state in sorted(self.streams.items())
                if state.pending
            },
            "authorization_ok": self._build_authorization_audit()["ok"],
        }


def replay_events(events: Iterable[Event]) -> ReplayResult:
    return Replay(events).run()


def ceil_div(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


def _levels_for_reason(reason: str) -> set[str]:
    if reason == "both":
        return {"connection", "stream"}
    if reason == "connection_window":
        return {"connection"}
    if reason == "stream_window":
        return {"stream"}
    return set()


def _aggregate_limiting_level(blocked: list[dict[str, Any]]) -> str | None:
    if not blocked:
        return None
    levels = {
        level
        for item in blocked
        for level in _levels_for_reason(item["reason"])
    }
    if levels == {"connection", "stream"}:
        return "both"
    if "connection" in levels:
        return "connection"
    if "stream" in levels:
        return "stream"
    return None


def _rank_counter(
    counter: Counter[int],
    streams: dict[int, StreamState],
    max_frame_size: int,
) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for stream_id, count in counter.items():
        state = streams.get(stream_id)
        ranked.append(
            {
                "stream_id": stream_id,
                "count": count,
                "priority_weight": state.priority_weight if state else 0,
                "pending": state.pending if state else 0,
                "unemitted_frames": (
                    ceil_div(state.pending, max_frame_size) if state else 0
                ),
                "open": state.is_open if state else False,
            }
        )
    ranked.sort(
        key=lambda item: (
            -item["count"],
            -item["priority_weight"],
            -item["pending"],
            item["stream_id"],
        )
    )
    return ranked
