from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any


DEFAULT_SEED = 20261206


def generate_event_stream(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Generate the fixed-seed request/completion stream.

    The scenario intentionally includes one low-retention long batch, a valid
    renewal, a combination that exactly fills a residual one-slice shortfall,
    and a later re-grant of the evicted batch.  The seed controls the late
    completion tick and the batch token of the long request.
    """

    rng = random.Random(seed)
    long_completion_tick = 20 + rng.randint(0, 2)
    long_batch_id = f"batch-a-long-01-{rng.getrandbits(16):04x}"
    events: list[dict[str, Any]] = [
        {
            "tick": 0,
            "type": "request",
            "replica_id": "scanner-a-long-01",
            "batch_id": long_batch_id,
        },
        {
            "tick": 1,
            "type": "request",
            "replica_id": "scanner-b-flow-01",
            "batch_id": "batch-b-flow-01",
        },
        {
            "tick": 2,
            "type": "request",
            "replica_id": "scanner-c-flow-01",
            "batch_id": "batch-c-flow-01",
        },
        {
            "tick": 3,
            "type": "request",
            "replica_id": "scanner-a-mini-01",
            "batch_id": "batch-a-mini-01",
        },
        {
            "tick": 4,
            "type": "complete",
            "replica_id": "scanner-b-flow-01",
            "batch_id": "batch-b-flow-01",
        },
        {
            "tick": 5,
            "type": "renew",
            "replica_id": "scanner-a-mini-01",
            "batch_id": "batch-a-mini-01",
            "extra_slices": 1,
        },
        {
            "tick": 6,
            "type": "complete",
            "replica_id": "scanner-c-flow-01",
            "batch_id": "batch-c-flow-01",
        },
        {
            "tick": 6,
            "type": "complete",
            "replica_id": "scanner-a-mini-01",
            "batch_id": "batch-a-mini-01",
        },
        {
            "tick": 7,
            "type": "request",
            "replica_id": "scanner-b-catchup-01",
            "batch_id": "batch-b-catchup-01",
        },
        {
            "tick": 8,
            "type": "request",
            "replica_id": "scanner-b-probe-01",
            "batch_id": "batch-b-probe-01",
        },
        {
            "tick": 9,
            "type": "request",
            "replica_id": "scanner-c-fast-01",
            "batch_id": "batch-c-fast-01",
        },
        {
            "tick": 9,
            "type": "request",
            "replica_id": "scanner-b-mini-02",
            "batch_id": "batch-b-mini-02",
        },
        {
            "tick": 9,
            "type": "request",
            "replica_id": "scanner-c-mini-02",
            "batch_id": "batch-c-mini-02",
        },
        {
            "tick": 10,
            "type": "complete",
            "replica_id": "scanner-c-mini-02",
            "batch_id": "batch-c-mini-02",
        },
        {
            "tick": 12,
            "type": "complete",
            "replica_id": "scanner-b-mini-02",
            "batch_id": "batch-b-mini-02",
        },
        {
            "tick": 13,
            "type": "complete",
            "replica_id": "scanner-b-catchup-01",
            "batch_id": "batch-b-catchup-01",
        },
        {
            "tick": 18,
            "type": "complete",
            "replica_id": "scanner-b-probe-01",
            "batch_id": "batch-b-probe-01",
        },
        {
            "tick": 18,
            "type": "complete",
            "replica_id": "scanner-c-fast-01",
            "batch_id": "batch-c-fast-01",
        },
        {
            "tick": long_completion_tick,
            "type": "complete",
            "replica_id": "scanner-a-long-01",
            "batch_id": long_batch_id,
        },
    ]
    for index, event in enumerate(events, start=1):
        event["event_id"] = f"evt-{index:03d}"
    # Keep a stable key order in the emitted JSON.
    events = [
        {
            "event_id": event["event_id"],
            "tick": event["tick"],
            "type": event["type"],
            "replica_id": event["replica_id"],
            **{
                key: value
                for key, value in event.items()
                if key not in {"event_id", "tick", "type", "replica_id"}
            },
        }
        for event in events
    ]
    return {
        "stream_version": "events-v1",
        "seed": seed,
        "generated_by": "app/event_generator.py",
        "note": (
            "Fixed-seed logical-time request/completion/renew stream for the "
            "shared inference card."
        ),
        "events": events,
    }


def write_event_stream(
    output_path: str | Path,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    stream = generate_event_stream(seed)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(stream, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return stream

