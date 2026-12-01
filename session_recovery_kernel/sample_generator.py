#!/usr/bin/env python3
"""Generate a deterministic device-control event stream and reconnect script."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any


DEFAULT_SEED = 20261202
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "data" / "sample_stream.json"

DEVICE_SESSIONS = (
    ("printer-alpha", "job-1001"),
    ("printer-beta", "job-1002"),
    ("printer-gamma", "job-1003"),
    ("printer-delta", "job-1004"),
)


def _control_command(
    rng: random.Random,
    session_id: str,
    event_seq: int,
    event_type: str,
    layer: int,
) -> dict[str, Any]:
    if event_type == "task_started":
        action = "start_print"
        payload: dict[str, Any] = {
            "action": action,
            "job_name": session_id,
            "layer": 0,
            "nozzle_temp_c": rng.choice((205, 210, 215)),
            "bed_temp_c": rng.choice((55, 60, 65)),
        }
    elif event_type == "completion_confirmed":
        action = "confirm_complete"
        payload = {
            "action": action,
            "layer": layer,
            "result": "success",
            "checksum": f"{rng.getrandbits(32):08x}",
        }
    else:
        action = "apply_layer"
        payload = {
            "action": action,
            "layer": layer,
            "feed_rate_mm_s": rng.choice((45, 50, 55, 60)),
            "extruder_temp_c": rng.choice((208, 212, 216)),
            "fan_percent": rng.choice((40, 55, 70, 85)),
        }
    payload["command_id"] = f"{session_id}-cmd-{event_seq:04d}"
    return payload


def generate_stream(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Build a reproducible interleaved stream and disconnect/reconnect script."""

    rng = random.Random(seed)
    session_order = list(DEVICE_SESSIONS)
    sequences = {session_id: 0 for _, session_id in session_order}
    layers = {session_id: 0 for _, session_id in session_order}
    events: list[dict[str, Any]] = []

    target_event_count = 72
    while len(events) < target_event_count:
        device_id, session_id = rng.choice(session_order)
        sequences[session_id] += 1
        event_seq = sequences[session_id]

        if event_seq == 1:
            event_type = "task_started"
            acknowledge = False
        elif event_seq % 7 == 0:
            event_type = "completion_confirmed"
            acknowledge = True
        else:
            event_type = "layer_state_changed"
            layers[session_id] += 1
            acknowledge = False

        event = {
            "stream_index": len(events),
            "device_id": device_id,
            "session_id": session_id,
            "event_seq": event_seq,
            "event_type": event_type,
            "command": _control_command(
                rng, session_id, event_seq, event_type, layers[session_id]
            ),
            "ack_requested": acknowledge,
        }
        events.append(event)

    # Every session has one disconnection. Reconnect after four more session
    # events so that at least part of the reconnect gap is observable.
    operations: list[dict[str, Any]] = []
    op_seq = 1
    for session_position, (_, session_id) in enumerate(session_order):
        session_event_positions = [
            event["stream_index"]
            for event in events
            if event["session_id"] == session_id
        ]
        disconnect_after = session_event_positions[min(3 + session_position, 6)]
        reconnect_after = session_event_positions[
            min(7 + session_position, len(session_event_positions) - 1)
        ]
        operations.append(
            {
                "op_seq": op_seq,
                "after_stream_index": disconnect_after,
                "action": "disconnect",
                "session_id": session_id,
            }
        )
        op_seq += 1
        operations.append(
            {
                "op_seq": op_seq,
                "after_stream_index": reconnect_after,
                "action": "reconnect",
                "session_id": session_id,
            }
        )
        op_seq += 1

    # Exercise the no-duplicate-on-repeated-reconnect rule explicitly.
    repeated_session = session_order[0][1]
    repeated_positions = [
        event["stream_index"]
        for event in events
        if event["session_id"] == repeated_session
    ]
    operations.append(
        {
            "op_seq": op_seq,
            "after_stream_index": repeated_positions[
                min(9, len(repeated_positions) - 1)
            ],
            "action": "reconnect",
            "session_id": repeated_session,
        }
    )

    operations.sort(key=lambda op: (op["after_stream_index"], op["op_seq"]))
    return {
        "format_version": 1,
        "generator": "session-recovery-fixed-stream",
        "seed": seed,
        "sessions": [
            {"device_id": device_id, "session_id": session_id}
            for device_id, session_id in session_order
        ],
        "events": events,
        "operations": operations,
    }


def write_stream(stream: dict[str, Any], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output.with_suffix(output.suffix + ".tmp")
    temp_path.write_text(
        json.dumps(stream, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(output)


def load_stream(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a fixed-seed printer control event stream."
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    stream = generate_stream(args.seed)
    write_stream(stream, args.out)
    print(
        json.dumps(
            {
                "output": str(args.out),
                "seed": args.seed,
                "events": len(stream["events"]),
                "operations": len(stream["operations"]),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
