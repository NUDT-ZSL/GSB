"""Fixed-seed geothermal telemetry/alarm document stream generator."""

from __future__ import annotations

import copy
import random
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_SEED = 42
DEFAULT_RECORD_COUNT = 36


def _scenario_positions(count: int) -> dict[int, str]:
    if count < 12:
        raise ValueError("record_count must be at least 12")
    raw_positions = [
        max(2, round(count * 0.30)),
        max(3, round(count * 0.45)),
        max(4, round(count * 0.60)),
        max(5, round(count * 0.72)),
        max(6, round(count * 0.83)),
        max(7, min(count, round(count * 0.93))),
    ]
    labels = [
        "duplicate_report",
        "same_version_different_content",
        "version_regression",
        "nonmonotonic_write",
        "missing_field",
        "invalid_timestamp",
    ]
    positions = sorted(set(raw_positions))
    if len(positions) != len(labels):
        raise ValueError("record_count is too small to place all scenarios")
    return dict(zip(positions, labels))


def _fresh_record(
    rng: random.Random,
    seq: int,
    station_id: str,
    measurement_key: str,
    version: int,
    base_time: datetime,
) -> dict[str, Any]:
    collected_at = base_time + timedelta(minutes=seq, seconds=rng.randrange(0, 55))
    return {
        "write_seq": seq,
        "station_id": station_id,
        "measurement_key": measurement_key,
        "collected_at": collected_at.isoformat(timespec="seconds"),
        "temperature": round(rng.uniform(42.0, 96.0), 2),
        "flow": round(rng.uniform(5.0, 48.0), 2),
        "alarm_level": rng.choice([0, 0, 0, 1, 2]),
        "document_version": version,
        "scenario": "normal",
    }


def generate_scenario(
    seed: int = DEFAULT_SEED,
    record_count: int = DEFAULT_RECORD_COUNT,
) -> dict[str, Any]:
    """Generate a deterministic stream containing all required edge cases.

    Chinese measurement keys, duplicate network reports, same-version content
    conflicts, version rollback, an out-of-order sequence, missing fields and
    invalid timestamps are all represented.  The generator intentionally keeps
    the raw stream in source order so callers can validate ordering.
    """

    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    if not isinstance(record_count, int) or isinstance(record_count, bool):
        raise ValueError("record_count must be an integer")

    rng = random.Random(seed)
    special = _scenario_positions(record_count)
    base_time = datetime(2026, 12, 8, 0, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    points = [
        ("GEO-01", "地热井/井口温度"),
        ("GEO-01", "地热井/瞬时流量"),
        ("GEO-02", "换热站/回水温度"),
        ("GEO-02", "板换/一次侧流量"),
    ]

    records: list[dict[str, Any]] = []
    latest_by_key: dict[str, dict[str, Any]] = {}
    latest_version_by_key: dict[str, int] = {}

    for raw_seq in range(1, record_count + 1):
        scenario = special.get(raw_seq, "normal")
        station_id, point = rng.choice(points)
        key = f"{station_id}/{point}"

        if scenario == "normal":
            version = latest_version_by_key.get(key, 0) + 1
            record = _fresh_record(
                rng, raw_seq, station_id, point, version, base_time
            )
            latest_version_by_key[key] = version
            latest_by_key[key] = copy.deepcopy(record)
            records.append(record)
            continue

        if not latest_by_key:
            raise ValueError("scenario placement requires earlier normal records")

        target_key = sorted(latest_by_key)[raw_seq % len(latest_by_key)]
        base = latest_by_key[target_key]
        record = copy.deepcopy(base)
        record["scenario"] = scenario

        if scenario == "duplicate_report":
            record["write_seq"] = raw_seq
            record["collected_at"] = base["collected_at"]
        elif scenario == "same_version_different_content":
            record["write_seq"] = raw_seq
            record["document_version"] = base["document_version"]
            record["temperature"] = round(float(base["temperature"]) + 1.37, 2)
            record["flow"] = round(float(base["flow"]) + 0.81, 2)
            record["alarm_level"] = (int(base["alarm_level"]) + 1) % 3
        elif scenario == "version_regression":
            record["write_seq"] = raw_seq
            record["document_version"] = max(0, int(base["document_version"]) - 1)
            record["temperature"] = round(float(base["temperature"]) - 2.0, 2)
        elif scenario == "nonmonotonic_write":
            record["write_seq"] = max(0, raw_seq - 2)
        elif scenario == "missing_field":
            record["write_seq"] = raw_seq
            record.pop("alarm_level", None)
        elif scenario == "invalid_timestamp":
            record["write_seq"] = raw_seq
            record["collected_at"] = "2026-13-40T25:61:00+08:00"
        else:
            raise AssertionError(f"unknown scenario {scenario}")

        records.append(record)

    return {
        "generator": "geokv.fixed_seed.v1",
        "seed": seed,
        "record_count": len(records),
        "records": records,
        "scenario_tags": sorted(set(special.values())),
        "points": [f"{station}/{point}" for station, point in points],
    }
