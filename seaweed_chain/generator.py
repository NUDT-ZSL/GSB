"""Deterministic telemetry + snapshot-event generator.

All randomness comes from a seeded ``random.Random`` so the emitted JSON is
byte-for-byte reproducible.  Logical time is the contiguous write sequence
number: a snapshot created at ``time=t`` visibly contains every write with
``seq <= t``.
"""

from __future__ import annotations

import copy
import math
import random
from typing import Any

from .config import CHANNEL_KEYS
from .model import FORMAT_NAME, validate_scenario


# cadence = probability that a channel emits one sample in a logical minute.
CHANNEL_SPECS: dict[str, dict[str, Any]] = {
    "DO": {"name": "溶氧", "cadence": 1.00, "base": 760, "amp": 58, "period": 1440,
           "noise": 13, "lo": 470, "hi": 985, "anomaly": True},
    "PH": {"name": "pH", "cadence": 0.92, "base": 742, "amp": 16, "period": 720,
           "noise": 5, "lo": 690, "hi": 825, "anomaly": False},
    "TEMP": {"name": "水温", "cadence": 0.97, "base": 2250, "amp": 240, "period": 1440,
             "noise": 10, "lo": 1720, "hi": 2980, "anomaly": False},
    "SAL": {"name": "盐度", "cadence": 0.20, "base": 3200, "amp": 70, "period": 2880,
            "noise": 7, "lo": 2980, "hi": 3480, "anomaly": False},
    "FLOW": {"name": "流速", "cadence": 0.42, "base": 48, "amp": 20, "period": 180,
             "noise": 9, "lo": 8, "hi": 140, "anomaly": True},
}


def _clamp(value: float, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(round(value))))


def _sample_value(key: str, minute: int, rng: random.Random, anomalies: list[int]) -> int:
    spec = CHANNEL_SPECS[key]
    phase = 2.0 * math.pi * minute / spec["period"]
    if key == "TEMP":
        wave = spec["amp"] * math.sin(phase - 1.2)
    elif key == "FLOW":
        wave = spec["amp"] * math.sin(phase) + rng.randint(-6, 6)
    else:
        wave = spec["amp"] * math.sin(phase)
    value = spec["base"] + wave + rng.randint(-spec["noise"], spec["noise"])
    if spec.get("anomaly") and rng.random() < 0.012:
        if key == "DO":
            value -= rng.randint(120, 260)
        else:
            value += rng.randint(25, 55)
        anomalies.append(minute)
    return _clamp(value, spec["lo"], spec["hi"])


def generate_scenario(
    seed: int = 20261203,
    minutes: int = 1800,
    gap_range: tuple[int, int] = (8, 14),
    delete_count: int | None = None,
    channels: list[str] | None = None,
) -> dict[str, Any]:
    """Generate one reproducible scenario dictionary."""
    rng = random.Random(seed)
    channel_keys = channels or CHANNEL_KEYS
    unknown = [key for key in channel_keys if key not in CHANNEL_SPECS]
    if unknown:
        raise ValueError(f"未知通道: {unknown}")

    writes: list[dict[str, int | str]] = []
    seq = 0
    seq_after_minute: dict[int, int] = {}
    anomaly_minutes: list[int] = []

    for minute in range(1, minutes + 1):
        for key in channel_keys:
            # Force every channel to report in the first three minutes so the
            # earliest snapshots already have a full channel view.
            if minute > 3 and rng.random() > CHANNEL_SPECS[key]["cadence"]:
                continue
            value = _sample_value(key, minute, rng, anomaly_minutes)
            seq += 1
            writes.append({"seq": seq, "key": key, "value": value})
        seq_after_minute[minute] = seq

    total_writes = seq
    events: list[dict[str, Any]] = []
    creates: list[tuple[int, int, int]] = []  # (version, minute, cutoff_seq)
    create_minutes: set[int] = set()

    minute = 6
    version = 0
    while minute <= minutes - 12:
        if creates:
            minute += rng.randint(gap_range[0], gap_range[1])
        if minute > minutes - 12:
            break
        version += 1
        cutoff = seq_after_minute[minute]
        reason = "anomaly" if any(abs(minute - am) <= 2 for am in anomaly_minutes) else "scheduled"
        event = {
            "event_id": len(events) + 1,
            "kind": "create",
            "version": version,
            "time": cutoff,
            "minute": minute,
            "reason": reason,
        }
        events.append(event)
        creates.append((version, minute, cutoff))
        create_minutes.add(minute)

    create_total = len(creates)
    if delete_count is None:
        delete_count = max(6, create_total // 14)
    delete_count = max(0, min(delete_count, max(0, create_total - 3)))

    # Deletes are biased toward older snapshots, leaving at least three live
    # snapshots and typically an old live snapshot pinning sparse-channel blocks.
    older_pool = list(range(0, max(1, int(create_total * 2 / 3))))
    if len(older_pool) < delete_count:
        older_pool = list(range(create_total))
    target_indexes = rng.sample(older_pool, delete_count)

    used_minutes = set(create_minutes)
    for index in sorted(target_indexes):
        target_version, create_minute, _ = creates[index]
        delete_minute = None
        for _ in range(60):
            candidate = rng.randint(create_minute + 4, min(minutes - 2, create_minute + 45))
            if candidate not in used_minutes:
                delete_minute = candidate
                break
        if delete_minute is None:
            delete_minute = create_minute + 5
        used_minutes.add(delete_minute)
        events.append(
            {
                "event_id": 0,
                "kind": "delete",
                "version": target_version,
                "time": seq_after_minute[delete_minute],
                "minute": delete_minute,
            }
        )

    events.sort(key=lambda event: (event["time"], 0 if event["kind"] == "create" else 1))
    for event_index, event in enumerate(events, start=1):
        event["event_id"] = event_index

    scenario = {
        "format": FORMAT_NAME,
        "seed": seed,
        "generator": "seaweed_chain.generator.generate_scenario",
        "channels": channel_keys,
        "channel_names": {key: CHANNEL_SPECS[key]["name"] for key in channel_keys},
        "logical_clock": "write_seq",
        "description": "海藻养殖观测站多通道遥测确定性样本（分钟级采样，逻辑时刻=写入序号）",
        "writes": writes,
        "snapshot_events": events,
    }
    validate_scenario(scenario)
    return scenario


def build_old_snapshot_sample() -> dict[str, Any]:
    """Hand-crafted sample where an OLD live snapshot uniquely pins SAL block.

    Layout (seq contiguous 1..30):
      SAL@seq4=3012 (block blk-000004) is the effective value of snapshot v10
      (cutoff 10) and of the later-deleted snapshot v15 (cutoff 14).
      v20/v30 see newer SAL blocks (seq17/29).  Hence blk-000004 has exactly
      one live referencer (v10) and must survive compaction; reading SAL at
      v10 must return 3012.
    """
    write_rows: list[tuple[int, str, int]] = [
        (1, "DO", 800), (2, "SAL", 3010), (3, "DO", 802), (4, "SAL", 3012),
        (5, "PH", 750), (6, "DO", 810), (7, "PH", 752), (8, "DO", 815),
        (9, "TEMP", 2200), (10, "DO", 820), (11, "DO", 821), (12, "DO", 822),
        (13, "PH", 755), (14, "DO", 825), (15, "TEMP", 2210), (16, "DO", 830),
        (17, "SAL", 3088), (18, "DO", 835), (19, "PH", 760), (20, "DO", 840),
        (21, "TEMP", 2220), (22, "DO", 845), (23, "SAL", 3090), (24, "DO", 850),
        (25, "PH", 762), (26, "DO", 855), (27, "TEMP", 2230), (28, "DO", 860),
        (29, "SAL", 3095), (30, "DO", 865),
    ]
    writes = [{"seq": seq, "key": key, "value": value} for seq, key, value in write_rows]
    events = [
        {"event_id": 1, "kind": "create", "version": 10, "time": 10, "reason": "scheduled"},
        {"event_id": 2, "kind": "create", "version": 15, "time": 14, "reason": "scheduled"},
        {"event_id": 3, "kind": "delete", "version": 15, "time": 16},
        {"event_id": 4, "kind": "create", "version": 20, "time": 20, "reason": "anomaly"},
        {"event_id": 5, "kind": "create", "version": 30, "time": 30, "reason": "scheduled"},
    ]
    scenario = {
        "format": FORMAT_NAME,
        "seed": "old-snapshot-fixed",
        "generator": "seaweed_chain.generator.build_old_snapshot_sample",
        "channels": ["DO", "PH", "TEMP", "SAL"],
        "channel_names": {key: CHANNEL_SPECS[key]["name"] for key in ["DO", "PH", "TEMP", "SAL"]},
        "logical_clock": "write_seq",
        "description": "旧存活快照 v10 独占引用 SAL blk-000004 的防误删验证样本",
        "writes": writes,
        "snapshot_events": events,
        "focus": {"key": "SAL", "snapshot_version": 10, "expected_value": 3012,
                  "expected_block_id": "blk-000004"},
    }
    validate_scenario(scenario)
    return scenario


def extend_scenario(scenario: dict[str, Any], extra_writes: int = 12) -> dict[str, Any]:
    """Append writes and a new strictly-higher snapshot version (chain growth)."""
    extended = copy.deepcopy(scenario)
    channels = extended.get("channels") or CHANNEL_KEYS
    seq = len(extended["writes"])
    for offset in range(extra_writes):
        seq += 1
        key = channels[offset % len(channels)]
        extended["writes"].append({"seq": seq, "key": key, "value": 1000 + offset})

    last_time = max(int(event["time"]) for event in extended["snapshot_events"])
    max_version = max(
        int(event["version"])
        for event in extended["snapshot_events"]
        if event["kind"] == "create"
    )
    new_time = last_time + 1
    extended["snapshot_events"].append(
        {
            "event_id": len(extended["snapshot_events"]) + 1,
            "kind": "create",
            "version": max_version + 1,
            "time": new_time,
            "reason": "anomaly",
        }
    )
    extended["extended_from_seed"] = scenario.get("seed")
    validate_scenario(extended)
    return extended
