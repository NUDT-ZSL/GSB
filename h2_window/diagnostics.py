"""Per-stream window and scheduling diagnostics over exported ledgers."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from .errors import E_INVALID_ARGUMENT, E_STREAM_UNKNOWN, fail
from .io_utils import read_json, read_jsonl


def diagnose(
    ledger_rows: Iterable[dict[str, Any]],
    stream_id: int,
    start_time: int | None = None,
    end_time: int | None = None,
    blocking_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if isinstance(stream_id, bool) or not isinstance(stream_id, int) or stream_id <= 0:
        raise fail(E_INVALID_ARGUMENT, "stream_id must be a positive integer")
    if start_time is None:
        start_time = 0
    if end_time is None:
        end_time = 2**63 - 1
    if (
        isinstance(start_time, bool)
        or not isinstance(start_time, int)
        or start_time < 0
    ):
        raise fail(E_INVALID_ARGUMENT, "start_time must be a non-negative integer")
    if (
        isinstance(end_time, bool)
        or not isinstance(end_time, int)
        or end_time < 0
    ):
        raise fail(E_INVALID_ARGUMENT, "end_time must be a non-negative integer")
    if start_time > end_time:
        raise fail(E_INVALID_ARGUMENT, "start_time must not exceed end_time")

    stream_key = str(stream_id)
    rows = [
        row
        for row in ledger_rows
        if row.get("record_type", "event") == "event"
    ]
    if not any(stream_key in row.get("stream_windows", {}) for row in rows):
        raise fail(
            E_STREAM_UNKNOWN,
            f"stream {stream_id} does not appear in the ledger",
        )

    timeline: list[dict[str, Any]] = []
    reason_counts: Counter[str] = Counter()
    blocked_points = 0
    frames_for_stream = 0
    bytes_for_stream = 0

    for row in rows:
        time = row["time"]
        if time < start_time or time > end_time:
            continue
        if stream_key not in row.get("stream_windows", {}):
            continue
        pending = row.get("pending", {}).get(stream_key, 0)
        stream_window = row["stream_windows"][stream_key]
        connection_window = row["connection"]["after"]
        is_open = stream_id in row.get(
            "open_streams",
            [stream_id],
        )
        sendable = (
            min(max(connection_window, 0), max(stream_window, 0))
            if is_open
            else 0
        )

        blocked_entry = next(
            (
                item
                for item in row.get("blocked_streams", [])
                if item["stream_id"] == stream_id
            ),
            None,
        )
        if blocked_entry is not None:
            blocked_points += 1
            reason_counts[blocked_entry["reason"]] += 1

        stream_frames = [
            frame
            for frame in row.get("frames", [])
            if frame["stream_id"] == stream_id
        ]
        frames_for_stream += len(stream_frames)
        bytes_for_stream += sum(frame["length"] for frame in stream_frames)

        settings_change = next(
            (
                item
                for item in row.get("settings_changes", [])
                if item["stream_id"] == stream_id
            ),
            None,
        )

        timeline.append(
            {
                "seq": row["seq"],
                "time": time,
                "event_type": row["event_type"],
                "connection_window": connection_window,
                "stream_window": stream_window,
                "stream_open": is_open,
                "pending": pending,
                "sendable_bytes": sendable,
                "event_is_for_stream": row.get("source_stream") == stream_id,
                "blocked": blocked_entry is not None,
                "blocking_reason": (
                    blocked_entry["reason"] if blocked_entry is not None else None
                ),
                "unemitted_frames": (
                    blocked_entry["unemitted_frames"]
                    if blocked_entry is not None
                    else 0
                ),
                "competition_ranking": (
                    blocked_entry.get("competition_ranking", [])
                    if blocked_entry is not None
                    else []
                ),
                "connection_consumers": (
                    blocked_entry.get("connection_consumers", [])
                    if blocked_entry is not None
                    else []
                ),
                "dominant_competitor": (
                    blocked_entry.get("dominant_competitor")
                    if blocked_entry is not None
                    else None
                ),
                "scheduled_frames": stream_frames,
                "settings_change": settings_change,
            }
        )

    episodes = _filter_episodes(
        blocking_report or {},
        stream_id=stream_id,
        start_time=start_time,
        end_time=end_time,
    )
    return {
        "query": {
            "stream_id": stream_id,
            "from_time": start_time,
            "to_time": (
                end_time
                if end_time != 2**63 - 1
                else None
            ),
        },
        "timeline": timeline,
        "blocking_episodes": episodes,
        "summary": {
            "event_count": len(timeline),
            "blocked_point_count": blocked_points,
            "blocking_reason_counts": dict(sorted(reason_counts.items())),
            "scheduled_frame_count": frames_for_stream,
            "scheduled_bytes": bytes_for_stream,
            "first_time": timeline[0]["time"] if timeline else None,
            "last_time": timeline[-1]["time"] if timeline else None,
        },
    }


def diagnose_files(
    ledger_path: str | Path,
    stream_id: int,
    start_time: int | None = None,
    end_time: int | None = None,
    blocking_path: str | Path | None = None,
) -> dict[str, Any]:
    rows = read_jsonl(ledger_path)
    blocking = read_json(blocking_path) if blocking_path is not None else None
    return diagnose(
        rows,
        stream_id=stream_id,
        start_time=start_time,
        end_time=end_time,
        blocking_report=blocking,
    )


def _filter_episodes(
    blocking_report: dict[str, Any],
    *,
    stream_id: int,
    start_time: int,
    end_time: int,
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for episode in blocking_report.get("episodes", []):
        if episode.get("stream_id") != stream_id:
            continue
        episode_start = episode.get("start_time", 0)
        episode_end = episode.get("end_time")
        if episode_end is None:
            episode_end = end_time
        if episode_start > end_time or episode_end < start_time:
            continue
        selected = dict(episode)
        selected["snapshots"] = [
            snapshot
            for snapshot in episode.get("snapshots", [])
            if start_time <= snapshot.get("time", 0) <= end_time
        ]
        filtered.append(selected)
    return filtered
