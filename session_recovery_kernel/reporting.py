#!/usr/bin/env python3
"""Structured recovery reports and reference-comparison reports."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .reference_sim import compare_with_reference, run_reference
except ImportError:
    from reference_sim import compare_with_reference, run_reference


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(path)


def _session_report(session: dict[str, Any]) -> dict[str, Any]:
    episodes = session.get("episodes", [])
    replay_sequence: list[int] = []
    for episode in episodes:
        replay_sequence.extend(
            int(event_seq) for event_seq in episode["replay_sequence"]
        )

    deduplicated_count = sum(
        int(episode["deduplicated_count"]) for episode in episodes
    )
    anomalies = [
        {
            "attempt_no": episode["attempt_no"],
            **anomaly,
        }
        for episode in episodes
        for anomaly in episode.get("event_anomalies", [])
    ]
    pending_queue = session.get("pending_queue", [])
    pending_sequences = [
        int(item["event_seq"]) for item in pending_queue
    ]
    pending_queue_strict = all(
        left < right
        for left, right in zip(pending_sequences, pending_sequences[1:])
    )
    if not pending_queue_strict:
        order_check = "FAIL"
    elif any(episode["order_check"] == "REPAIRED" for episode in episodes):
        order_check = "REPAIRED"
    elif any(episode["order_check"] == "FAIL" for episode in episodes):
        order_check = "FAIL"
    else:
        order_check = "PASS"
    latest_snapshot = session.get("latest_snapshot")
    if latest_snapshot is not None:
        frozen_point = latest_snapshot["frozen_ack_seq"]
        frozen_stream_index = latest_snapshot["frozen_stream_index"]
        frozen_at = latest_snapshot["frozen_at"]
    else:
        frozen_point = session.get("frozen_ack_seq")
        frozen_stream_index = session.get("frozen_stream_index")
        frozen_at = session.get("frozen_at")

    checks = {
        "pending_count_matches": (
            int(session["pending_event_count"]) == len(pending_queue)
        ),
        "pending_after_recovery_point": all(
            event_seq > int(session["recovery_point"])
            for event_seq in pending_sequences
        ),
        "replay_count_matches": all(
            int(episode["replay_count"])
            == len(episode["replay_sequence"])
            for episode in episodes
        ),
        "replay_episode_sequences_strict": all(
            all(
                left < right
                for left, right in zip(
                    episode["replay_sequence"],
                    episode["replay_sequence"][1:],
                )
            )
            for episode in episodes
        ),
        "replay_not_duplicated_across_episodes": (
            len(replay_sequence) == len(set(replay_sequence))
        ),
        "replay_sequence_strict_across_episodes": all(
            left < right
            for left, right in zip(replay_sequence, replay_sequence[1:])
        ),
        "pending_queue_strict": pending_queue_strict,
    }
    return {
        "session_id": session["session_id"],
        "device_id": session["device_id"],
        "connected": session["connected"],
        "recovery_point": int(session["recovery_point"]),
        "last_ack_seq": int(session["last_ack_seq"]),
        "replay_from": int(session["recovery_point"]) + 1,
        "frozen_point": frozen_point,
        "frozen_stream_index": frozen_stream_index,
        "frozen_at": frozen_at,
        "skipped_while_frozen": int(session["skipped_while_frozen"]),
        "reconnect_count": int(session["reconnect_count"]),
        "pending_event_count": len(pending_queue),
        "pending_queue": pending_queue,
        "replay_event_count": len(replay_sequence),
        "replay_count": len(replay_sequence),
        "replay_sequence": replay_sequence,
        "deduplicated_count": deduplicated_count,
        "order_check": order_check,
        "event_anomalies": anomalies,
        "episodes": episodes,
        "consistency": {
            "ok": all(checks.values()),
            "checks": checks,
        },
    }


def build_recovery_report(kernel: Any) -> dict[str, Any]:
    sessions = kernel.list_sessions()
    session_reports = [_session_report(session) for session in sessions]
    return {
        "format_version": 1,
        "generated_at": _utc_now(),
        "database": str(kernel.db_path),
        "summary": {
            "session_count": len(session_reports),
            "pending_event_count": sum(
                session["pending_event_count"]
                for session in session_reports
            ),
            "replay_event_count": sum(
                session["replay_event_count"] for session in session_reports
            ),
            "deduplicated_count": sum(
                session["deduplicated_count"]
                for session in session_reports
            ),
            "all_consistent": all(
                session["consistency"]["ok"] for session in session_reports
            ),
        },
        "sessions": session_reports,
    }


def build_verification_report(
    kernel: Any,
    stream: dict[str, Any],
    until_index: int | None = None,
) -> dict[str, Any]:
    kernel_sessions = kernel.list_sessions()
    reference = run_reference(
        stream,
        until_index=until_index,
        extra_operations=kernel.get_diagnostic_operations(),
    )
    comparison = compare_with_reference(kernel_sessions, reference)
    return {
        "format_version": 1,
        "generated_at": _utc_now(),
        "database": str(kernel.db_path),
        "seed": stream.get("seed"),
        "events_processed": reference["events_processed"],
        "ok": comparison["ok"],
        "mismatch_count": comparison["mismatch_count"],
        "mismatches": comparison["mismatches"],
        "sessions": comparison["sessions"],
    }


def write_recovery_report(
    kernel: Any, output_path: str | Path
) -> dict[str, Any]:
    report = build_recovery_report(kernel)
    _write_json_atomic(Path(output_path), report)
    return report


def write_verification_report(
    kernel: Any,
    stream: dict[str, Any],
    output_path: str | Path,
    until_index: int | None = None,
) -> dict[str, Any]:
    report = build_verification_report(
        kernel, stream, until_index=until_index
    )
    _write_json_atomic(Path(output_path), report)
    return report
