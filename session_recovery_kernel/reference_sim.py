#!/usr/bin/env python3
"""Independent, naive per-event reference simulation.

This module intentionally does not import the persistent kernel. It rebuilds
expected replay sequences from the same immutable JSON stream using simple
in-memory lists and sets.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ReferenceSession:
    session_id: str
    device_id: str
    last_ack: int = 0
    connected: bool = True
    frozen_point: int = 0
    frozen_at_operation: int | None = None
    skipped_while_frozen: int = 0
    queue: list[int] = field(default_factory=list)
    missed_while_frozen: list[int] = field(default_factory=list)
    delivered: set[int] = field(default_factory=set)
    episodes: list[dict[str, Any]] = field(default_factory=list)


def _ensure_session(
    sessions: dict[str, ReferenceSession],
    session_id: str,
    device_id: str,
) -> ReferenceSession:
    session = sessions.get(session_id)
    if session is None:
        session = ReferenceSession(
            session_id=session_id,
            device_id=device_id,
        )
        sessions[session_id] = session
    elif session.device_id != device_id:
        raise ValueError(
            f"session {session_id!r} has conflicting device ids"
        )
    return session


def _ingest(session: ReferenceSession, event: dict[str, Any]) -> None:
    if not session.connected:
        session.skipped_while_frozen += 1
        session.missed_while_frozen.append(int(event["event_seq"]))
        return

    event_seq = int(event["event_seq"])
    if event_seq <= session.last_ack:
        return

    if event_seq not in session.queue:
        session.queue.append(event_seq)

    if event.get("ack_requested", False):
        session.last_ack = max(session.last_ack, event_seq)
        session.queue = [
            seq for seq in session.queue if seq > session.last_ack
        ]


def _disconnect(
    session: ReferenceSession, after_stream_index: int
) -> None:
    if not session.connected:
        return
    session.connected = False
    session.frozen_point = session.last_ack
    session.frozen_at_operation = after_stream_index
    session.skipped_while_frozen = 0
    session.missed_while_frozen = []


def _reconnect(
    session: ReferenceSession, after_stream_index: int
) -> None:
    if session.connected:
        return

    # Events observed on the bus during the freeze were catalogued, not queued.
    # Reconnect catches them up before canonical replay.
    for event_seq in session.missed_while_frozen:
        if event_seq > session.last_ack and event_seq not in session.queue:
            session.queue.append(event_seq)
    session.missed_while_frozen = []

    # Rebuild canonical sequence order from the persisted queue semantics:
    # strictly ascending event sequence, first occurrence wins.
    unique: list[int] = []
    seen: set[int] = set()
    for event_seq in sorted(session.queue):
        if event_seq > session.last_ack and event_seq not in seen:
            seen.add(event_seq)
            unique.append(event_seq)

    replay_sequence = [
        event_seq
        for event_seq in unique
        if event_seq not in session.delivered
    ]
    session.delivered.update(replay_sequence)
    session.episodes.append(
        {
            "attempt_no": len(session.episodes) + 1,
            "recovery_point": session.last_ack,
            "frozen_point": session.frozen_point,
            "replay_sequence": replay_sequence,
            "replay_count": len(replay_sequence),
            "after_stream_index": after_stream_index,
        }
    )
    session.connected = True


def run_reference(
    stream: dict[str, Any],
    until_index: int | None = None,
    extra_operations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    events = stream["events"]
    last_index = len(events) - 1
    target = last_index if until_index is None else min(until_index, last_index)
    operations_by_index: dict[int, list[dict[str, Any]]] = {}
    operations = list(stream.get("operations", []))
    operations.extend(extra_operations or [])
    for operation in operations:
        operations_by_index.setdefault(
            int(operation["after_stream_index"]), []
        ).append(operation)
    for operation_list in operations_by_index.values():
        operation_list.sort(key=lambda operation: int(operation["op_seq"]))

    sessions: dict[str, ReferenceSession] = {}
    for stream_index in range(0, target + 1):
        event = events[stream_index]
        session = _ensure_session(
            sessions,
            str(event["session_id"]),
            str(event["device_id"]),
        )
        _ingest(session, event)

        for operation in operations_by_index.get(stream_index, []):
            op_session = _ensure_session(
                sessions,
                str(operation["session_id"]),
                str(event["device_id"]),
            )
            action = operation["action"]
            if action == "disconnect":
                _disconnect(op_session, stream_index)
            elif action == "reconnect":
                _reconnect(op_session, stream_index)
            else:
                raise ValueError(f"unknown operation action: {action!r}")

    return {
        "events_processed": target + 1,
        "sessions": {
            session_id: {
                "session_id": session_id,
                "device_id": session.device_id,
                "last_ack_seq": session.last_ack,
                "connected": session.connected,
                "frozen_point": session.frozen_point,
                "skipped_while_frozen": session.skipped_while_frozen,
                "pending_queue": sorted(
                    seq for seq in session.queue if seq > session.last_ack
                ),
                "episodes": session.episodes,
            }
            for session_id, session in sorted(sessions.items())
        },
    }


def _sequence_mismatches(
    session_id: str,
    attempt_no: int,
    kernel_sequence: list[int],
    reference_sequence: list[int],
) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    max_length = max(len(kernel_sequence), len(reference_sequence))
    for position in range(max_length):
        kernel_seq = (
            kernel_sequence[position] if position < len(kernel_sequence) else None
        )
        reference_seq = (
            reference_sequence[position]
            if position < len(reference_sequence)
            else None
        )
        if kernel_seq == reference_seq:
            continue
        if kernel_seq is None:
            mismatch_type = "MISSING_REPLAY_EVENT"
        elif reference_seq is None:
            mismatch_type = "EXTRA_REPLAY_EVENT"
        else:
            mismatch_type = "REPLAY_ORDER_MISMATCH"
        mismatches.append(
            {
                "session_id": session_id,
                "attempt_no": attempt_no,
                "position": position,
                "mismatch_type": mismatch_type,
                "event_seq": (
                    kernel_seq if kernel_seq is not None else reference_seq
                ),
                "kernel_event_seq": kernel_seq,
                "reference_event_seq": reference_seq,
            }
        )
    return mismatches


def compare_with_reference(
    kernel_sessions: list[dict[str, Any]],
    reference: dict[str, Any],
) -> dict[str, Any]:
    kernel_by_id = {
        session["session_id"]: session for session in kernel_sessions
    }
    reference_by_id = reference["sessions"]
    all_session_ids = sorted(set(kernel_by_id) | set(reference_by_id))
    all_mismatches: list[dict[str, Any]] = []
    session_results: list[dict[str, Any]] = []

    for session_id in all_session_ids:
        kernel_session = kernel_by_id.get(session_id)
        reference_session = reference_by_id.get(session_id)
        mismatches: list[dict[str, Any]] = []

        if kernel_session is None:
            mismatches.append(
                {
                    "session_id": session_id,
                    "mismatch_type": "MISSING_KERNEL_SESSION",
                    "event_seq": None,
                }
            )
        elif reference_session is None:
            mismatches.append(
                {
                    "session_id": session_id,
                    "mismatch_type": "EXTRA_KERNEL_SESSION",
                    "event_seq": None,
                }
            )
        else:
            if int(kernel_session["last_ack_seq"]) != int(
                reference_session["last_ack_seq"]
            ):
                mismatches.append(
                    {
                        "session_id": session_id,
                        "mismatch_type": "ACK_POINT_MISMATCH",
                        "event_seq": int(reference_session["last_ack_seq"]),
                        "kernel_ack_seq": int(
                            kernel_session["last_ack_seq"]
                        ),
                        "reference_ack_seq": int(
                            reference_session["last_ack_seq"]
                        ),
                    }
                )

            kernel_queue = [
                int(item["event_seq"])
                for item in kernel_session["pending_queue"]
            ]
            reference_queue = [
                int(item) for item in reference_session["pending_queue"]
            ]
            if kernel_queue != reference_queue:
                max_length = max(len(kernel_queue), len(reference_queue))
                for position in range(max_length):
                    kernel_seq = (
                        kernel_queue[position]
                        if position < len(kernel_queue)
                        else None
                    )
                    reference_seq = (
                        reference_queue[position]
                        if position < len(reference_queue)
                        else None
                    )
                    if kernel_seq == reference_seq:
                        continue
                    mismatches.append(
                        {
                            "session_id": session_id,
                            "mismatch_type": "PENDING_QUEUE_MISMATCH",
                            "position": position,
                            "event_seq": (
                                kernel_seq
                                if kernel_seq is not None
                                else reference_seq
                            ),
                            "kernel_event_seq": kernel_seq,
                            "reference_event_seq": reference_seq,
                        }
                    )

            kernel_episodes = kernel_session.get("episodes", [])
            reference_episodes = reference_session.get("episodes", [])
            if len(kernel_episodes) != len(reference_episodes):
                mismatches.append(
                    {
                        "session_id": session_id,
                        "mismatch_type": "RECONNECT_EPISODE_COUNT_MISMATCH",
                        "event_seq": None,
                        "kernel_episode_count": len(kernel_episodes),
                        "reference_episode_count": len(reference_episodes),
                    }
                )
            for index in range(min(len(kernel_episodes), len(reference_episodes))):
                kernel_episode = kernel_episodes[index]
                reference_episode = reference_episodes[index]
                attempt_no = int(reference_episode["attempt_no"])
                if int(kernel_episode["recovery_point"]) != int(
                    reference_episode["recovery_point"]
                ):
                    mismatches.append(
                        {
                            "session_id": session_id,
                            "attempt_no": attempt_no,
                            "mismatch_type": "EPISODE_RECOVERY_POINT_MISMATCH",
                            "event_seq": int(
                                reference_episode["recovery_point"]
                            ),
                            "kernel_recovery_point": int(
                                kernel_episode["recovery_point"]
                            ),
                            "reference_recovery_point": int(
                                reference_episode["recovery_point"]
                            ),
                        }
                    )
                mismatches.extend(
                    _sequence_mismatches(
                        session_id,
                        attempt_no,
                        [
                            int(seq)
                            for seq in kernel_episode.get(
                                "replay_sequence", []
                            )
                        ],
                        [
                            int(seq)
                            for seq in reference_episode.get(
                                "replay_sequence", []
                            )
                        ],
                    )
                )

        all_mismatches.extend(mismatches)
        session_results.append(
            {
                "session_id": session_id,
                "ok": not mismatches,
                "mismatches": mismatches,
                "kernel_episodes": (
                    kernel_session.get("episodes", [])
                    if kernel_session is not None
                    else []
                ),
                "reference_episodes": (
                    reference_session.get("episodes", [])
                    if reference_session is not None
                    else []
                ),
            }
        )

    return {
        "ok": not all_mismatches,
        "events_processed": reference["events_processed"],
        "mismatch_count": len(all_mismatches),
        "mismatches": all_mismatches,
        "sessions": session_results,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Naive per-event reference replay simulator."
    )
    parser.add_argument(
        "--stream",
        type=Path,
        default=Path(__file__).resolve().parent
        / "data"
        / "sample_stream.json",
    )
    parser.add_argument("--until-index", type=int)
    parser.add_argument("--out", type=Path)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    with args.stream.open("r", encoding="utf-8") as handle:
        stream = json.load(handle)
    reference = run_reference(stream, until_index=args.until_index)
    text = json.dumps(reference, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "ok": True,
                    "output": str(args.out),
                    "events_processed": reference["events_processed"],
                },
                ensure_ascii=False,
            )
        )
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
