"""Deterministic switchyard message-stream generator."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .model import INSERTION_POLICIES, SCHEMA_VERSION, STATIC_EXACT_LOOKUP
from .util import entry_size_bytes, write_json

DEFAULT_SEED = 20261207
DEFAULT_MESSAGE_COUNT = 32
DEFAULT_POLICY = "insert_absent"

STATIONS = ("BJ-SW-01", "SH-SW-02", "GZ-SW-03", "WX-SW-04")
TRAINS = {
    "BJ-SW-01": ("G1701", "G1702", "D1703"),
    "SH-SW-02": ("G2201", "G2202", "D2203"),
    "GZ-SW-03": ("G3101", "G3102", "D3103"),
    "WX-SW-04": ("G4101", "G4102", "D4103"),
}
JOB_TYPES = ("formation_change", "arrival", "departure")
PAYLOAD_KINDS = ("load_list", "arrival_event", "departure_event")
HOT_FIELD_NAMES = ("station-code", "train-id", "job-type", "event-kind")

STATIC_FIELDS = (
    (":method", "POST"),
    (":path", "/rail/switchyard/events"),
    ("content-type", "application/json"),
    ("x-yard-protocol", "rail-event-v1"),
    ("x-priority", "normal"),
)


def _field(name: str, value: str) -> dict[str, str]:
    return {"name": name, "value": value}


def _is_static(name: str, value: str) -> bool:
    return (name, value) in STATIC_EXACT_LOOKUP


def _message_fields(
    message_index: int,
    station_code: str,
    train_id: str,
    job_type: str,
    payload_kind: str,
    hot_repeat_after_long_tail: bool,
) -> tuple[list[dict[str, str]], list[str]]:
    fields = [_field(name, value) for name, value in STATIC_FIELDS]
    tags = ["static-reference", "hot-reference"]
    fields.extend(
        (
            _field("station-code", station_code),
            _field("train-id", train_id),
            _field("job-type", job_type),
            _field("event-kind", payload_kind),
        )
    )

    # Values stay short and repetitive for hot headers.  Long-tail fields use a
    # message-unique suffix, producing alternating hot/long-tail insertions.
    station_number = STATIONS.index(station_code) + 1
    fields.extend(
        (
            _field("track-no", f"T{(message_index % 3) + 1}"),
            _field("formation-id", f"F{station_number}-{message_index % 4 + 1:02d}"),
            _field("wagon-count", str(36 + (message_index * 3) % 18)),
            _field("load-list-id", f"LL-{message_index + 1:05d}"),
            _field("sequence-no", f"{message_index + 1:05d}"),
            _field("dispatch-note", f"check-{message_index + 1:05d}"),
            _field("platform-no", f"P{(message_index % 5) + 1}"),
        )
    )
    tags.append("long-tail-probe")

    if hot_repeat_after_long_tail:
        fields.append(_field("station-code", station_code))
        tags.append("hot-recheck")
    if message_index == 0:
        tags.append("capacity-exact-fill")
    if message_index > 0:
        tags.append("eviction-competition")
    return fields, tags


def _scenario_payload(
    message_index: int,
    station_code: str,
    train_id: str,
    payload_kind: str,
    rng: random.Random,
) -> dict[str, Any]:
    if payload_kind == "load_list":
        wagons = []
        for item_index in range(3):
            wagons.append(
                {
                    "wagon": f"W{(message_index + 1) * 10 + item_index:04d}",
                    "destination": STATIONS[(STATIONS.index(station_code) + item_index) % len(STATIONS)],
                    "load_tons": rng.choice((18, 22, 26, 30)),
                }
            )
        return {"loads": wagons}
    return {
        "event_sequence": message_index + 1,
        "train_id": train_id,
        "yard": station_code,
    }


def _first_message_insert_bytes(fields: list[dict[str, str]]) -> int:
    unique: set[tuple[str, str]] = set()
    total = 0
    for field in fields:
        key = (field["name"], field["value"])
        if key in STATIC_EXACT_LOOKUP or key in unique:
            continue
        unique.add(key)
        total += entry_size_bytes(field["name"], field["value"])
    return total


def generate_scenario(
    seed: int = DEFAULT_SEED,
    message_count: int = DEFAULT_MESSAGE_COUNT,
    *,
    encoder_capacity: int | None = None,
    decoder_capacity: int | None = None,
    max_capacity: int | None = None,
    insertion_policy: str = DEFAULT_POLICY,
) -> dict[str, Any]:
    """Build a fully deterministic scenario object.

    When capacities are omitted, the encoder capacity is set to the exact byte
    total of the first message's dynamic insertions.  The next insertion must
    therefore evict the oldest hot entry, making the capacity-exhaustion branch
    visible without tolerances or rounding.
    """

    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if isinstance(message_count, bool) or not isinstance(message_count, int) or message_count < 1:
        raise ValueError("message_count must be a positive integer")
    if insertion_policy not in INSERTION_POLICIES:
        raise ValueError(f"insertion_policy must be one of {', '.join(INSERTION_POLICIES)}")

    rng = random.Random(seed)
    start_time = datetime(2026, 12, 7, 8, 0, 0, tzinfo=timezone.utc)
    messages: list[dict[str, Any]] = []
    first_fields: list[dict[str, str]] | None = None

    for message_index in range(message_count):
        station_code = STATIONS[(message_index // 2) % len(STATIONS)]
        station_index = STATIONS.index(station_code)
        train_id = TRAINS[station_code][(message_index // 4 + station_index) % len(TRAINS[station_code])]
        job_type = JOB_TYPES[(message_index + station_index) % len(JOB_TYPES)]
        payload_kind = PAYLOAD_KINDS[(message_index + station_index) % len(PAYLOAD_KINDS)]
        # Repeat a hot reference after long-tail probes once the table is full.
        fields, tags = _message_fields(
            message_index,
            station_code,
            train_id,
            job_type,
            payload_kind,
            hot_repeat_after_long_tail=message_index > 0 and message_index % 2 == 0,
        )
        if message_index == 0:
            first_fields = fields

        event_time = start_time + timedelta(minutes=message_index * 7, seconds=message_index % 11)
        # A deterministic subset is delivered late relative to the 90 s alert
        # threshold, which is surfaced in the station summary.
        latency_seconds = rng.choice((8, 19, 41, 73, 115, 168, 241))
        received_at = event_time + timedelta(seconds=latency_seconds)
        messages.append(
            {
                "message_id": f"SY-{message_index + 1:06d}",
                "station_code": station_code,
                "train_id": train_id,
                "job_type": job_type,
                "payload_kind": payload_kind,
                "event_time": event_time.isoformat().replace("+00:00", "Z"),
                "received_at": received_at.isoformat().replace("+00:00", "Z"),
                "header_fields": fields,
                "generator_tags": tags,
                "payload": _scenario_payload(message_index, station_code, train_id, payload_kind, rng),
            }
        )

    assert first_fields is not None
    exact_fill = _first_message_insert_bytes(first_fields)
    auto_exact_fill = encoder_capacity is None
    if encoder_capacity is None:
        encoder_capacity = exact_fill
    if decoder_capacity is None:
        # The simulated terminal advertises a smaller table than the encoder.
        decoder_capacity = max(0, encoder_capacity - 24)
    if max_capacity is None:
        max_capacity = encoder_capacity + 192
    for label, value in (
        ("encoder_capacity", encoder_capacity),
        ("decoder_capacity", decoder_capacity),
        ("max_capacity", max_capacity),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{label} must be a non-negative integer")
    if encoder_capacity > max_capacity or decoder_capacity > max_capacity:
        raise ValueError("dynamic table capacities must not exceed max_capacity")

    if not auto_exact_fill or encoder_capacity != exact_fill:
        messages[0]["generator_tags"] = [
            tag
            for tag in messages[0]["generator_tags"]
            if tag != "capacity-exact-fill"
        ]

    stress_cases: list[dict[str, Any]] = []
    if auto_exact_fill and encoder_capacity == exact_fill:
        stress_cases.append(
            {
                "kind": "capacity_exact_fill",
                "message_id": messages[0]["message_id"],
                "expected_used_bytes": exact_fill,
            }
        )
    if message_count >= 2:
        stress_cases.append(
            {
                "kind": "first_eviction",
                "triggered_by_message_id": messages[1]["message_id"],
                "note": "a dynamic insertion after a full table evicts the oldest entry",
            }
        )
    if message_count >= 5:
        stress_cases.append(
            {
                "kind": "hot_field_reference_competition",
                "messages": [messages[2]["message_id"], messages[4]["message_id"]],
                "note": "a hot station-code reference follows long-tail inserts",
            }
        )

    defaults = {
        "encoder_dynamic_table_capacity": encoder_capacity,
        "decoder_dynamic_table_capacity": decoder_capacity,
        "max_table_capacity": max_capacity,
        "insertion_policy": insertion_policy,
        "eviction_policy": "fifo",
        "hot_field_names": list(HOT_FIELD_NAMES),
        "entry_overhead_bytes": 0,
        "late_threshold_seconds": 90,
    }
    station_configs = [
        {"station_code": station, **defaults}
        for station in STATIONS
    ]
    declaration = {
        "encoder_dynamic_table_capacity": encoder_capacity,
        "decoder_dynamic_table_capacity": decoder_capacity,
        "max_table_capacity": max_capacity,
    }
    for message in messages:
        message["capacity_declaration"] = dict(declaration)

    scenario = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "description": (
            "Deterministic rail switchyard stream with repetitive hot headers, "
            "long-tail insert pressure, exact encoder-table fill and decoder "
            "capacity mismatch."
        ),
        "defaults": defaults,
        "station_configs": station_configs,
        "messages": messages,
        "generator": {
            "algorithm": "railcodec/fixed-seed-v1",
            "message_count": message_count,
            "first_message_dynamic_bytes": exact_fill,
            "encoder_capacity": encoder_capacity,
            "decoder_capacity": decoder_capacity,
            "max_capacity": max_capacity,
            "policy": insertion_policy,
            "stress_cases": stress_cases,
        },
    }
    return scenario


def generate_to_file(
    path: str,
    seed: int = DEFAULT_SEED,
    message_count: int = DEFAULT_MESSAGE_COUNT,
    **kwargs: Any,
) -> dict[str, Any]:
    scenario = generate_scenario(seed, message_count, **kwargs)
    write_json(Path(path), scenario)
    return scenario
