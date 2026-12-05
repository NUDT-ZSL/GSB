"""Independent reference replay used to cross-check the main window kernel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Iterable

from .errors import E_PROTOCOL_LIMIT, E_WINDOW_OVERFLOW, fail
from .events import (
    DEFAULT_CONNECTION_WINDOW,
    DEFAULT_INITIAL_STREAM_WINDOW,
    DEFAULT_MAX_FRAME_SIZE,
    DEFAULT_PRIORITY_WEIGHT,
    MAX_FRAME_SIZE_LIMIT,
    MAX_WINDOW_SIZE,
    Event,
)

if TYPE_CHECKING:
    from .core import ReplayResult


@dataclass
class RefStream:
    stream_id: int
    send_window: int
    initial_window: int
    weight: int
    pending: int = 0
    open: bool = True
    sent_total: int = 0
    granted_total: int = 0


@dataclass
class ReferenceResult:
    steps: list[dict[str, Any]]
    frames: list[dict[str, Any]]
    final_connection_window: int
    final_streams: dict[int, dict[str, Any]]
    connection_sent_total: int
    connection_granted_total: int

    @property
    def summary(self) -> dict[str, Any]:
        return {
            "event_count": len(self.steps),
            "frame_count": len(self.frames),
            "sent_bytes": sum(frame["length"] for frame in self.frames),
            "final_connection_window": self.final_connection_window,
            "final_stream_windows": {
                str(stream_id): values["send_window"]
                for stream_id, values in sorted(self.final_streams.items())
            },
            "connection_sent_total": self.connection_sent_total,
            "connection_granted_total": self.connection_granted_total,
        }


class ReferenceReplay:
    """A second, independent implementation of the replay semantics."""

    def __init__(self, events: Iterable[Event]):
        self.events = list(events)
        self.connection_window = DEFAULT_CONNECTION_WINDOW
        self.connection_sent_total = 0
        self.connection_granted_total = DEFAULT_CONNECTION_WINDOW
        self.initial_window = DEFAULT_INITIAL_STREAM_WINDOW
        self.max_frame = DEFAULT_MAX_FRAME_SIZE
        self.streams: dict[int, RefStream] = {}
        self.steps: list[dict[str, Any]] = []
        self.frames: list[dict[str, Any]] = []

    def run(self) -> ReferenceResult:
        for event in self.events:
            self._apply(event)
        final_streams = {
            stream_id: {
                "send_window": stream.send_window,
                "pending": stream.pending,
                "open": stream.open,
                "sent_total": stream.sent_total,
                "granted_total": stream.granted_total,
            }
            for stream_id, stream in sorted(self.streams.items())
        }
        return ReferenceResult(
            steps=self.steps,
            frames=self.frames,
            final_connection_window=self.connection_window,
            final_streams=final_streams,
            connection_sent_total=self.connection_sent_total,
            connection_granted_total=self.connection_granted_total,
        )

    def _apply(self, event: Event) -> None:
        frames_start = len(self.frames)
        settings_changes: list[dict[str, Any]] = []

        if event.kind == "HEADERS":
            assert event.stream_id is not None
            weight = (
                event.priority.weight
                if event.priority is not None
                else DEFAULT_PRIORITY_WEIGHT
            )
            self.streams[event.stream_id] = RefStream(
                stream_id=event.stream_id,
                send_window=self.initial_window,
                initial_window=self.initial_window,
                weight=weight,
                granted_total=self.initial_window,
            )
        elif event.kind == "DATA":
            assert event.stream_id is not None and event.length is not None
            self.streams[event.stream_id].pending += event.length
        elif event.kind == "PRIORITY":
            assert event.stream_id is not None and event.priority is not None
            self.streams[event.stream_id].weight = event.priority.weight
        elif event.kind == "WINDOW_UPDATE":
            assert event.increment is not None
            if event.stream_id == 0:
                if self.connection_window + event.increment > MAX_WINDOW_SIZE:
                    raise fail(
                        E_WINDOW_OVERFLOW,
                        "connection send window would exceed protocol maximum",
                        seq=event.seq,
                    )
                self.connection_window += event.increment
                self.connection_granted_total += event.increment
            else:
                stream = self.streams[event.stream_id]
                if stream.send_window + event.increment > MAX_WINDOW_SIZE:
                    raise fail(
                        E_WINDOW_OVERFLOW,
                        f"stream {stream.stream_id} send window would exceed protocol maximum",
                        seq=event.seq,
                    )
                stream.send_window += event.increment
                stream.granted_total += event.increment
        elif event.kind == "RST_STREAM":
            assert event.stream_id is not None
            stream = self.streams[event.stream_id]
            stream.pending = 0
            stream.open = False
        elif event.kind == "SETTINGS":
            settings_changes = self._settings(event)
        else:  # pragma: no cover
            raise AssertionError(event.kind)

        self._drain(event.seq, event.time)

        blocked = {}
        for stream_id, stream in self.streams.items():
            if stream.open and stream.pending > 0:
                if stream.send_window <= 0 and self.connection_window <= 0:
                    reason = "both"
                elif self.connection_window <= 0:
                    reason = "connection_window"
                elif stream.send_window <= 0:
                    reason = "stream_window"
                else:
                    reason = None
                if reason is not None:
                    blocked[str(stream_id)] = {
                        "reason": reason,
                        "pending": stream.pending,
                        "unemitted_frames": _ceil_div(
                            stream.pending, self.max_frame
                        ),
                    }

        step_frames = self.frames[frames_start:]
        self.steps.append(
            {
                "seq": event.seq,
                "time": event.time,
                "event_type": event.kind,
                "connection_window": self.connection_window,
                "stream_windows": {
                    str(stream_id): stream.send_window
                    for stream_id, stream in sorted(self.streams.items())
                },
                "pending": {
                    str(stream_id): stream.pending
                    for stream_id, stream in sorted(self.streams.items())
                    if stream.open
                },
                "frames": [
                    {
                        "stream_id": frame["stream_id"],
                        "length": frame["length"],
                    }
                    for frame in step_frames
                ],
                "settings_changes": settings_changes,
                "blocked_streams": blocked,
                "unemitted_frames": sum(
                    item["unemitted_frames"] for item in blocked.values()
                ),
                "limiting_levels": sorted(
                    {
                        level
                        for item in blocked.values()
                        for level in _levels(item["reason"])
                    }
                ),
            }
        )

    def _settings(self, event: Event) -> list[dict[str, Any]]:
        changes: list[dict[str, Any]] = []
        new_initial = event.settings.get("initial_window_size")
        new_max = event.settings.get("max_frame_size")
        if new_initial is not None:
            old_initial = self.initial_window
            delta = new_initial - old_initial
            for stream_id, stream in sorted(self.streams.items()):
                if not stream.open:
                    continue
                before = stream.send_window
                proposed = before + delta
                clamped_low = proposed < 0
                clamped_high = proposed > MAX_WINDOW_SIZE
                after = max(0, min(MAX_WINDOW_SIZE, proposed))
                if after > before:
                    stream.granted_total += after - before
                stream.send_window = after
                stream.initial_window = new_initial
                changes.append(
                    {
                        "stream_id": stream_id,
                        "old_initial_window_size": old_initial,
                        "new_initial_window_size": new_initial,
                        "requested_delta": delta,
                        "before": before,
                        "after": after,
                        "applied_delta": after - before,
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
            self.initial_window = new_initial
        if new_max is not None:
            if new_max < 16384 or new_max > MAX_FRAME_SIZE_LIMIT:
                raise fail(E_PROTOCOL_LIMIT, "max_frame_size outside range")
            self.max_frame = new_max
        return changes

    def _drain(self, source_event: int, time: int) -> None:
        while self.connection_window > 0:
            ready = [
                stream
                for stream in self.streams.values()
                if stream.open
                and stream.pending > 0
                and stream.send_window > 0
            ]
            if not ready:
                break
            ready.sort(key=lambda stream: (-stream.weight, stream.stream_id))
            stream = ready[0]
            length = min(
                stream.pending,
                stream.send_window,
                self.connection_window,
                self.max_frame,
            )
            if length <= 0:
                break
            self.connection_window -= length
            self.connection_sent_total += length
            stream.send_window -= length
            stream.pending -= length
            stream.sent_total += length
            if stream.sent_total > stream.granted_total:
                raise fail(
                    "E_AUTHORIZATION_VIOLATION",
                    f"stream {stream.stream_id} sent bytes exceed grants",
                    seq=source_event,
                )
            if self.connection_sent_total > self.connection_granted_total:
                raise fail(
                    "E_AUTHORIZATION_VIOLATION",
                    "connection sent bytes exceed grants",
                    seq=source_event,
                )
            self.frames.append(
                {
                    "stream_id": stream.stream_id,
                    "length": length,
                    "source_event": source_event,
                    "time": time,
                }
            )


def replay_reference(events: Iterable[Event]) -> ReferenceResult:
    return ReferenceReplay(events).run()


def verify_events(events: Iterable[Event], main_result: ReplayResult | None = None) -> dict[str, Any]:
    event_list = list(events)
    if main_result is None:
        from .core import replay_events

        main_result = replay_events(event_list)
    reference = replay_reference(event_list)
    comparison = compare_main_and_reference(main_result, reference)
    authorization = _audit_authorization(main_result, reference)
    ok = comparison["ok"] and authorization["ok"]
    return {
        "ok": ok,
        "event_count": len(event_list),
        "main_summary": main_result.summary,
        "reference_summary": reference.summary,
        "comparison": comparison,
        "authorization": authorization,
    }


def compare_main_and_reference(
    main_result: ReplayResult,
    reference: ReferenceResult,
) -> dict[str, Any]:
    mismatches: list[dict[str, Any]] = []
    main_steps = main_result.event_records
    ref_steps = reference.steps

    if len(main_steps) != len(ref_steps):
        mismatches.append(
            {
                "seq": None,
                "reasons": [
                    {
                        "field": "event_count",
                        "main": len(main_steps),
                        "reference": len(ref_steps),
                    }
                ],
            }
        )

    for main_step, ref_step in zip(main_steps, ref_steps):
        reasons: list[dict[str, Any]] = []
        if main_step["seq"] != ref_step["seq"]:
            reasons.append(
                {
                    "field": "seq",
                    "main": main_step["seq"],
                    "reference": ref_step["seq"],
                }
            )
        if main_step["time"] != ref_step["time"]:
            reasons.append(
                {
                    "field": "time",
                    "main": main_step["time"],
                    "reference": ref_step["time"],
                }
            )
        if main_step["connection"]["after"] != ref_step["connection_window"]:
            reasons.append(
                {
                    "field": "connection_window",
                    "main": main_step["connection"]["after"],
                    "reference": ref_step["connection_window"],
                }
            )

        _compare_mapping(
            reasons,
            "stream_windows",
            main_step["stream_windows"],
            ref_step["stream_windows"],
        )
        _compare_mapping(reasons, "pending", main_step["pending"], ref_step["pending"])

        main_frames = [
            {"stream_id": frame["stream_id"], "length": frame["length"]}
            for frame in main_step["frames"]
        ]
        if main_frames != ref_step["frames"]:
            reasons.append(
                {
                    "field": "frame_schedule",
                    "main": main_frames,
                    "reference": ref_step["frames"],
                }
            )

        if main_step["settings_changes"] != ref_step["settings_changes"]:
            reasons.append(
                {
                    "field": "settings_changes",
                    "main": main_step["settings_changes"],
                    "reference": ref_step["settings_changes"],
                }
            )

        main_blocked = {
            str(item["stream_id"]): {
                "reason": item["reason"],
                "pending": item["pending"],
                "unemitted_frames": item["unemitted_frames"],
            }
            for item in main_step["blocked_streams"]
        }
        if main_blocked != ref_step["blocked_streams"]:
            reasons.append(
                {
                    "field": "blocked_streams",
                    "main": main_blocked,
                    "reference": ref_step["blocked_streams"],
                }
            )

        if reasons:
            mismatches.append(
                {
                    "seq": main_step["seq"],
                    "time": main_step["time"],
                    "event_type": main_step["event_type"],
                    "reasons": reasons,
                }
            )

    return {
        "ok": not mismatches,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


def _compare_mapping(
    reasons: list[dict[str, Any]],
    field: str,
    main: dict[str, Any],
    reference: dict[str, Any],
) -> None:
    if main == reference:
        return
    keys = sorted(set(main) | set(reference), key=lambda value: int(value))
    differences = []
    for key in keys:
        if main.get(key) != reference.get(key):
            differences.append(
                {
                    "stream_id": int(key),
                    "main": main.get(key),
                    "reference": reference.get(key),
                }
            )
    reasons.append({"field": field, "differences": differences})


def _audit_authorization(
    main_result: ReplayResult,
    reference: ReferenceResult,
) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    for record in main_result.event_records:
        conn = record["connection_authorization"]
        if conn["sent_total"] > conn["granted_total"]:
            violations.append(
                {
                    "seq": record["seq"],
                    "stream_id": 0,
                    "sent_total": conn["sent_total"],
                    "granted_total": conn["granted_total"],
                }
            )
        for stream_id, totals in record["authorization"]["streams"].items():
            if totals["sent_total"] > totals["granted_total"]:
                violations.append(
                    {
                        "seq": record["seq"],
                        "stream_id": int(stream_id),
                        "sent_total": totals["sent_total"],
                        "granted_total": totals["granted_total"],
                    }
                )

    totals_by_stream = []
    for stream_id, values in sorted(reference.final_streams.items()):
        totals_by_stream.append(
            {
                "stream_id": stream_id,
                "sent_total": values["sent_total"],
                "granted_total": values["granted_total"],
                "within_limit": values["sent_total"] <= values["granted_total"],
            }
        )
    connection_ok = (
        reference.connection_sent_total <= reference.connection_granted_total
    )
    return {
        "ok": not violations
        and connection_ok
        and all(item["within_limit"] for item in totals_by_stream),
        "event_violations": violations,
        "connection": {
            "sent_total": reference.connection_sent_total,
            "granted_total": reference.connection_granted_total,
            "within_limit": connection_ok,
        },
        "streams": totals_by_stream,
    }


def _ceil_div(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


def _levels(reason: str) -> set[str]:
    if reason == "both":
        return {"connection", "stream"}
    if reason == "connection_window":
        return {"connection"}
    if reason == "stream_window":
        return {"stream"}
    return set()
