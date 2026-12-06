"""Deterministic synthetic telemetry and event generator."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .constants import SCHEMA_VERSION
from .util import write_json


class _SplitMix64:
    """Small deterministic PRNG independent of process hash randomization."""

    _MASK = (1 << 64) - 1

    def __init__(self, seed: int) -> None:
        self.state = seed & self._MASK

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & self._MASK
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & self._MASK
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & self._MASK
        return (value ^ (value >> 31)) & self._MASK

    def randrange(self, start: int, stop: int) -> int:
        if stop <= start:
            raise ValueError("stop must be greater than start")
        span = stop - start
        return start + int(self.next_u64() % span)


ROLE_SPECS = (
    {
        "role": "cache",
        "count": 7,
        "quotas": {"memory": 10000, "connections": 2400},
        "deviation_threshold": 3.0,
    },
    {
        "role": "edge",
        "count": 7,
        "quotas": {"memory": 12000, "connections": 1800},
        "deviation_threshold": 3.0,
    },
    {
        "role": "reader",
        "count": 6,
        "quotas": {"memory": 8000, "connections": 1200},
        "deviation_threshold": 3.0,
    },
)

BASE_RANGES = {
    ("cache", "memory"): (3600, 5200),
    ("cache", "connections"): (420, 900),
    ("edge", "memory"): (2600, 4700),
    ("edge", "connections"): (240, 680),
    ("reader", "memory"): (2100, 3600),
    ("reader", "connections"): (220, 620),
}

# (instance_id, metric) -> fixed linear leak.  Values are deliberately exact
# lines so truth-slope and truth-exhaustion comparisons are reproducible.
GROWTH_SPECS = {
    ("cache-06", "memory"): {
        "slope_per_second": 1.75,
        "base_range": (5600, 5800),
        "event_linked": True,
        "expected_action": "cleanup",
    },
    ("cache-06", "connections"): {
        "slope_per_second": 0.25,
        "base_range": (760, 940),
        "event_linked": True,
        "expected_action": "cleanup",
    },
    ("edge-07", "memory"): {
        "slope_per_second": 2.0,
        "base_range": (5600, 6200),
        "event_linked": False,
        "expected_action": "expand",
    },
    ("reader-05", "connections"): {
        "slope_per_second": 0.25,
        "base_range": (280, 380),
        "event_linked": False,
        "expected_action": "expand",
    },
}


def _instance_id(role: str, number: int) -> str:
    return f"{role}-{number:02d}"


def _instance_roles() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for spec in ROLE_SPECS:
        for number in range(1, spec["count"] + 1):
            mapping[_instance_id(spec["role"], number)] = spec["role"]
    return mapping


def _role_quotas(role: str) -> dict[str, int]:
    for spec in ROLE_SPECS:
        if spec["role"] == role:
            return dict(spec["quotas"])
    raise KeyError(role)


def _normal_values(
    *,
    role: str,
    instance_number: int,
    metric: str,
    quota: int,
    base: int,
    timestamps: list[int],
    interval_seconds: int,
    rng: _SplitMix64,
) -> tuple[list[int], str, int]:
    if instance_number == 1:
        pattern = "warmup"
        warmup_samples = min(8, max(1, len(timestamps) // 4))
        warmup_increment = max(
            1, math.ceil((quota * 0.012) / warmup_samples)
        )
        jitter_limit = 2 if metric == "memory" else 1
        values = [
            base
            + min(index, warmup_samples) * warmup_increment
            + rng.randrange(-jitter_limit, jitter_limit + 1)
            for index in range(len(timestamps))
        ]
        return values, pattern, 0

    pattern = "steady"
    drift_per_sample = instance_number - 1
    jitter_limit = 2 if metric == "memory" else 1
    values = [
        base
        + index * drift_per_sample
        + rng.randrange(-jitter_limit, jitter_limit + 1)
        for index in range(len(timestamps))
    ]
    return values, pattern, drift_per_sample


def _linear_values(
    *,
    base: int,
    timestamps: list[int],
    start_time: int,
    interval_seconds: int,
    requested_slope: float,
) -> tuple[list[int], float, int]:
    increment = max(1, int(round(requested_slope * interval_seconds)))
    actual_slope = increment / interval_seconds
    values = [
        base + ((timestamp - start_time) // interval_seconds) * increment
        for timestamp in timestamps
    ]
    return values, actual_slope, increment


def _affected_warmup_instances(role: str, count: int) -> list[str]:
    if count < 1:
        return []
    return [_instance_id(role, 1)]


def generate_bundle(
    seed: int,
    output_dir: str | Path,
    *,
    sample_count: int = 41,
    interval_seconds: int = 60,
    start_time: int = 1_000_000,
) -> dict[str, Any]:
    """Write deterministic telemetry/event/role/truth files.

    The same seed, sample count, interval and start time produce byte-for-byte
    identical JSON files.
    """
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise TypeError("seed must be an integer")
    if sample_count < 3:
        raise ValueError("sample_count must be at least 3")
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")

    rng = _SplitMix64(seed)
    timestamps = [
        start_time + index * interval_seconds for index in range(sample_count)
    ]
    end_time = timestamps[-1]

    role_payloads: list[dict[str, Any]] = []
    for spec in sorted(ROLE_SPECS, key=lambda item: item["role"]):
        role = str(spec["role"])
        role_payloads.append(
            {
                "role": role,
                "instances": [
                    _instance_id(role, number)
                    for number in range(1, int(spec["count"]) + 1)
                ],
                "quotas": dict(spec["quotas"]),
                "deviation_threshold": float(spec["deviation_threshold"]),
            }
        )

    telemetry_rows: list[dict[str, Any]] = []
    truth_entries: list[dict[str, Any]] = []
    normal_warmup: list[dict[str, Any]] = []

    for spec in sorted(ROLE_SPECS, key=lambda item: item["role"]):
        role = str(spec["role"])
        count = int(spec["count"])
        quotas = dict(spec["quotas"])
        for number in range(1, count + 1):
            instance_id = _instance_id(role, number)
            for metric in ("memory", "connections"):
                quota = int(quotas[metric])
                growth = GROWTH_SPECS.get((instance_id, metric))
                if growth is not None:
                    low, high = growth["base_range"]
                    base = rng.randrange(int(low), int(high) + 1)
                    values, actual_slope, increment = _linear_values(
                        base=base,
                        timestamps=timestamps,
                        start_time=start_time,
                        interval_seconds=interval_seconds,
                        requested_slope=float(growth["slope_per_second"]),
                    )
                    current_value = values[-1]
                    current_time = timestamps[-1]
                    if actual_slope > 0:
                        true_exhaustion_time = start_time + math.ceil(
                            (quota - base) / actual_slope
                        )
                    else:
                        true_exhaustion_time = None
                    truth_entries.append(
                        {
                            "instance_id": instance_id,
                            "role": role,
                            "metric": metric,
                            "pattern": "known_growth",
                            "event_linked": bool(growth["event_linked"]),
                            "expected_anomaly": True,
                            "expected_action": growth["expected_action"],
                            "true_slope_per_second": actual_slope,
                            "true_slope_per_sample": increment,
                            "initial_timestamp": timestamps[0],
                            "initial_value": base,
                            "current_timestamp": current_time,
                            "current_value": current_value,
                            "quota": quota,
                            "remaining_at_current": quota - current_value,
                            "true_exhaustion_time": true_exhaustion_time,
                            "formula": (
                                "ceil(initial_timestamp + "
                                "(quota - initial_value) / true_slope_per_second)"
                            ),
                        }
                    )
                else:
                    low, high = BASE_RANGES[(role, metric)]
                    base = rng.randrange(int(low), int(high) + 1)
                    values, pattern, drift_per_sample = _normal_values(
                        role=role,
                        instance_number=number,
                        metric=metric,
                        quota=quota,
                        base=base,
                        timestamps=timestamps,
                        interval_seconds=interval_seconds,
                        rng=rng,
                    )
                    if pattern == "warmup":
                        normal_warmup.append(
                            {
                                "instance_id": instance_id,
                                "role": role,
                                "metric": metric,
                                "pattern": pattern,
                                "expected_anomaly": False,
                                "nominal_drift_per_sample": drift_per_sample,
                            }
                        )

                for timestamp, value in zip(timestamps, values):
                    telemetry_rows.append(
                        {
                            "instance_id": instance_id,
                            "role": role,
                            "metric": metric,
                            "timestamp": timestamp,
                            "value": value,
                        }
                    )

    telemetry_rows.sort(
        key=lambda row: (
            row["role"],
            row["instance_id"],
            row["metric"],
            row["timestamp"],
        )
    )

    release_time = start_time + 300 + rng.randrange(0, 91)
    status_time = start_time + 1050 + rng.randrange(0, 91)
    late_release_time = start_time + 1740 + rng.randrange(0, 91)
    late_status_time = start_time + 2160 + rng.randrange(0, 91)
    warmups = {
        role: _affected_warmup_instances(role, count)
        for role, count in (
            (str(spec["role"]), int(spec["count"])) for spec in ROLE_SPECS
        )
    }
    cache_normal = [
        _instance_id("cache", number) for number in range(1, 6)
    ]
    edge_normal = [
        _instance_id("edge", number) for number in range(1, 7)
    ]
    reader_normal = [
        _instance_id("reader", number) for number in range(1, 5)
    ] + [_instance_id("reader", 6)]

    events = [
        {
            "event_id": "evt-001",
            "event_type": "chapter_release",
            "logical_time": release_time,
            "instances": sorted(
                set(cache_normal + ["cache-06"] + warmups["cache"] + warmups["edge"])
            ),
        },
        {
            "event_id": "evt-002",
            "event_type": "reading_status",
            "logical_time": status_time,
            "instances": sorted(
                set(
                    cache_normal
                    + ["cache-06"]
                    + warmups["cache"]
                    + warmups["edge"]
                    + warmups["reader"]
                )
            ),
        },
        {
            "event_id": "evt-003",
            "event_type": "chapter_release",
            "logical_time": late_release_time,
            "instances": sorted(set(edge_normal + reader_normal + warmups["cache"])),
        },
        {
            "event_id": "evt-004",
            "event_type": "reading_status",
            "logical_time": late_status_time,
            "instances": sorted(
                set(edge_normal + cache_normal + warmups["reader"] + ["cache-06"])
            ),
        },
    ]

    known_growth_by_instance: dict[str, dict[str, Any]] = {}
    for entry in truth_entries:
        item = known_growth_by_instance.setdefault(
            entry["instance_id"],
            {
                "instance_id": entry["instance_id"],
                "role": entry["role"],
                "metrics": [],
                "event_linked": False,
                "expected_action": entry["expected_action"],
            },
        )
        item["metrics"].append(entry["metric"])
        item["event_linked"] = bool(item["event_linked"] or entry["event_linked"])
        if entry["event_linked"]:
            item["expected_action"] = "cleanup"

    expected_anomalies = [
        {
            "instance_id": item["instance_id"],
            "role": item["role"],
            "metrics": sorted(item["metrics"]),
            "event_linked": item["event_linked"],
            "expected_action": item["expected_action"],
        }
        for item in sorted(
            known_growth_by_instance.values(), key=lambda item: item["instance_id"]
        )
    ]

    truth = {
        "schema_version": SCHEMA_VERSION,
        "generator": "dist_growth.generator",
        "seed": seed,
        "sample_count": sample_count,
        "interval_seconds": interval_seconds,
        "start_time": start_time,
        "end_time": end_time,
        "known_growth": sorted(
            truth_entries,
            key=lambda item: (item["instance_id"], item["metric"]),
        ),
        "normal_warmup": sorted(
            normal_warmup,
            key=lambda item: (item["instance_id"], item["metric"]),
        ),
        "expected_anomalies": expected_anomalies,
        "expected_isolated_instances": sorted(
            item["instance_id"]
            for item in expected_anomalies
            if not item["event_linked"]
        ),
        "conventions": {
            "timestamps": "integer logical seconds",
            "values": "integer units",
            "known_growth": "exact linear trend without noise",
            "true_exhaustion_time": (
                "ceil(start + (quota - initial_value) / true_slope_per_second)"
            ),
        },
    }

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    telemetry_payload = {
        "schema_version": SCHEMA_VERSION,
        "records": telemetry_rows,
    }
    events_payload = {
        "schema_version": SCHEMA_VERSION,
        "events": events,
    }
    roles_payload = {
        "schema_version": SCHEMA_VERSION,
        "deviation_threshold": 3.0,
        "roles": role_payloads,
    }
    write_json(output_path / "telemetry.json", telemetry_payload)
    write_json(output_path / "events.json", events_payload)
    write_json(output_path / "roles.json", roles_payload)
    write_json(output_path / "truth.json", truth)

    return {
        "seed": seed,
        "output_dir": str(output_path),
        "files": {
            "telemetry": str(output_path / "telemetry.json"),
            "events": str(output_path / "events.json"),
            "roles": str(output_path / "roles.json"),
            "truth": str(output_path / "truth.json"),
        },
        "telemetry_record_count": len(telemetry_rows),
        "event_count": len(events),
        "expected_anomalies": expected_anomalies,
    }

