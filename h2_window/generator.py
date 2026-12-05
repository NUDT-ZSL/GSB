"""Deterministic synthetic connection/stream event generator."""

from __future__ import annotations

import json
import random
from typing import Any

from .errors import E_INVALID_ARGUMENT, fail
from .events import MAX_WINDOW_SIZE


BASE_EVENT_COUNT = 40


def generate_events(seed: int = 42, event_count: int = 72) -> list[dict[str, Any]]:
    """Generate a deterministic event workload for the supplied seed.

    The scripted prefix deliberately creates a high-priority large tile that
    repeatedly consumes the connection window while smaller tiles wait.  The
    suffix is seed-driven but uses only the standard library's seeded PRNG.
    """

    if isinstance(seed, bool) or not isinstance(seed, int):
        raise fail(E_INVALID_ARGUMENT, "seed must be an integer")
    if isinstance(event_count, bool) or not isinstance(event_count, int):
        raise fail(E_INVALID_ARGUMENT, "event_count must be an integer")
    if event_count < BASE_EVENT_COUNT:
        raise fail(
            E_INVALID_ARGUMENT,
            f"event_count must be at least {BASE_EVENT_COUNT}",
        )

    rng = random.Random(seed)
    events: list[dict[str, Any]] = []

    def add(time: int, **fields: Any) -> None:
        events.append({"time": time, **fields})

    add(
        0,
        type="SETTINGS",
        initial_window_size=65535,
        max_frame_size=16384,
    )
    add(1, type="HEADERS", stream_id=1, priority={"weight": 256})
    add(1, type="HEADERS", stream_id=3, priority={"weight": 96})
    add(1, type="HEADERS", stream_id=5, priority={"weight": 16})
    add(2, type="HEADERS", stream_id=7, priority={"weight": 8})
    add(2, type="HEADERS", stream_id=9, priority={"weight": 4})
    add(3, type="PRIORITY", stream_id=3, priority={"weight": 128})

    add(4, type="DATA", stream_id=1, length=rng.randint(220000, 300000))
    add(5, type="DATA", stream_id=3, length=rng.randint(18000, 30000))
    add(5, type="DATA", stream_id=7, length=rng.randint(5000, 9000))
    add(6, type="WINDOW_UPDATE", stream_id=0, increment=65535)
    add(7, type="WINDOW_UPDATE", stream_id=1, increment=65535)
    add(8, type="DATA", stream_id=1, length=rng.randint(180000, 240000))
    add(9, type="DATA", stream_id=5, length=rng.randint(50000, 80000))

    add(10, type="SETTINGS", initial_window_size=32768)
    add(11, type="WINDOW_UPDATE", stream_id=3, increment=32768)
    add(11, type="WINDOW_UPDATE", stream_id=0, increment=20000)
    add(12, type="DATA", stream_id=9, length=rng.randint(15000, 25000))

    add(13, type="SETTINGS", initial_window_size=65535, max_frame_size=32768)
    add(14, type="WINDOW_UPDATE", stream_id=7, increment=65535)
    add(15, type="DATA", stream_id=3, length=rng.randint(40000, 65000))
    add(16, type="RST_STREAM", stream_id=7)
    add(17, type="WINDOW_UPDATE", stream_id=0, increment=65535)

    add(18, type="PRIORITY", stream_id=5, priority={"weight": 256})
    add(19, type="DATA", stream_id=5, length=rng.randint(90000, 130000))
    add(20, type="SETTINGS", initial_window_size=131072)
    add(20, type="WINDOW_UPDATE", stream_id=5, increment=131072)
    add(21, type="WINDOW_UPDATE", stream_id=0, increment=131072)
    add(22, type="DATA", stream_id=1, length=rng.randint(160000, 220000))

    add(23, type="RST_STREAM", stream_id=3)
    add(24, type="WINDOW_UPDATE", stream_id=0, increment=100000)
    add(25, type="DATA", stream_id=9, length=rng.randint(60000, 100000))
    add(26, type="SETTINGS", initial_window_size=65535)
    add(27, type="WINDOW_UPDATE", stream_id=9, increment=65535)
    add(28, type="DATA", stream_id=9, length=rng.randint(50000, 90000))
    add(29, type="WINDOW_UPDATE", stream_id=0, increment=65535)
    add(30, type="PRIORITY", stream_id=9, priority={"weight": 256})
    add(31, type="DATA", stream_id=9, length=rng.randint(80000, 140000))
    add(32, type="SETTINGS", max_frame_size=16384)
    add(33, type="WINDOW_UPDATE", stream_id=0, increment=65535)

    open_stream_ids = [1, 5, 9]
    logical_time = 34
    while len(events) < event_count:
        logical_time += rng.randint(1, 3)
        choice = rng.random()
        if choice < 0.62:
            stream_id = rng.choice(open_stream_ids)
            add(
                logical_time,
                type="DATA",
                stream_id=stream_id,
                length=rng.randint(8000, 140000),
            )
        elif choice < 0.84:
            add(
                logical_time,
                type="WINDOW_UPDATE",
                stream_id=0,
                increment=rng.randint(20000, 65535) % MAX_WINDOW_SIZE or 1,
            )
        else:
            stream_id = rng.choice(open_stream_ids)
            add(
                logical_time,
                type="WINDOW_UPDATE",
                stream_id=stream_id,
                increment=rng.randint(20000, 65535),
            )

    result: list[dict[str, Any]] = []
    for seq, event in enumerate(events, 1):
        normalised = {"seq": seq, "time": event["time"], "type": event["type"]}
        for key, value in event.items():
            if key not in {"time", "type"}:
                normalised[key] = value
        result.append(normalised)
    return result


def encode_event_stream(events: list[dict[str, Any]]) -> str:
    return "".join(
        json.dumps(
            event,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
        for event in events
    )
