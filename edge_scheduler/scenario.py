"""Fixed-seed scenario generation.

The generated sample deliberately contains small route lookups, heavy tile
scans, load spikes, node joins/failures, network jitter, missing sensors and
invalid jobs.  No wall-clock time or external service is involved.
"""

from __future__ import annotations

from typing import Any

import numpy as np

DEFAULT_SEED = 20261129
DEFAULT_HORIZON = 110
TARGET_ROWS_PER_SHARD = 12_000


def _history(avg: float, p95: float, samples: int) -> dict[str, float | int]:
    return {"avg_ticks": avg, "p95_ticks": p95, "samples": samples}


def _make_nodes(rng: np.random.Generator, horizon: int) -> list[dict[str, Any]]:
    node_defs = [
        ("edge-north-01", "north", 3072, 4, 18.0, 0.22, 0.0, 0, False, False),
        ("edge-north-02", "north", 2048, 8, 27.0, 0.31, 0.0, 0, False, False),
        ("edge-south-01", "south", 4096, 6, 21.0, 0.25, 0.0, 0, False, False),
        ("edge-south-02", "south", 1536, 3, 34.0, 0.39, 0.0, 0, False, True),
        ("edge-east-01", "east", 3072, 4, 58.0, 0.28, 0.0, 0, True, False),
        ("edge-east-02", "east", 2048, 4, 20.0, 0.27, 0.0, 14, False, False),
        ("edge-west-01", "west", 4096, 6, 24.0, 0.24, 0.0, 0, False, False),
        ("edge-west-02", "west", 2048, 4, 31.0, 0.36, 0.0, 36, False, False),
    ]
    tick_axis = np.arange(horizon + 8, dtype=float)
    nodes: list[dict[str, Any]] = []
    for idx, (
        node_id,
        region,
        memory_mb,
        cpu_slots,
        latency,
        base_load,
        _,
        joined_at,
        sensor_missing,
        zero_history,
    ) in enumerate(node_defs):
        phase = float(idx) * 0.83
        wave = 0.055 * np.sin((tick_axis + phase) / 6.7)
        jitter = rng.normal(0.0, 0.018, size=tick_axis.size)
        loads = np.clip(base_load + wave + jitter, 0.05, 0.93)
        history_zero = {
            "route_lookup": _history(0.0, 0.0, 0),
            "tile_scan": _history(0.0, 0.0, 0),
        }
        history_normal = {
            "route_lookup": _history(
                round(float(2.35 + idx * 0.19 + rng.uniform(-0.12, 0.12)), 3),
                round(float(3.05 + idx * 0.22), 3),
                24 + idx,
            ),
            "tile_scan": _history(
                round(float(2.85 + idx * 0.21 + rng.uniform(-0.15, 0.15)), 3),
                round(float(3.70 + idx * 0.24), 3),
                18 + idx,
            ),
        }
        nodes.append(
            {
                "id": node_id,
                "region": region,
                "memory_mb": memory_mb,
                "cpu_slots": cpu_slots,
                "center_latency_ms": float(latency),
                "joined_at": joined_at,
                "online_initial": joined_at == 0,
                "sensor_missing": bool(sensor_missing),
                "load_sequence": []
                if sensor_missing
                else [round(float(x), 5) for x in loads],
                "history": history_zero if zero_history else history_normal,
                "history_degraded": bool(zero_history),
            }
        )
    return nodes


def _make_jobs(rng: np.random.Generator) -> list[dict[str, Any]]:
    regions = ["north", "south", "east", "west"]
    jobs: list[dict[str, Any]] = []
    for index in range(38):
        roll = float(rng.random())
        if roll < 0.24:
            kind = "route_lookup"
            scan_rows = int(rng.integers(700, 5_500))
            road_span = int(rng.integers(8, 80))
            tile_span_x = int(rng.integers(0, 3))
            tile_span_y = int(rng.integers(0, 3))
        elif roll < 0.78:
            kind = "tile_scan"
            scan_rows = int(rng.integers(6_000, 28_000))
            road_span = int(rng.integers(10, 140))
            tile_span_x = int(rng.integers(1, 7))
            tile_span_y = int(rng.integers(1, 7))
        else:
            kind = "tile_scan"
            scan_rows = int(rng.integers(34_000, 72_000))
            road_span = int(rng.integers(40, 260))
            tile_span_x = int(rng.integers(3, 10))
            tile_span_y = int(rng.integers(3, 10))

        region = regions[int(rng.integers(0, len(regions)))]
        arrival = int(rng.integers(0, 63))
        road_start = int(rng.integers(1, 900))
        tile_x0 = int(rng.integers(1, 40))
        tile_y0 = int(rng.integers(1, 40))
        if kind == "route_lookup":
            deadline_ticks = int(rng.integers(14, 34))
        elif scan_rows >= 34_000:
            deadline_ticks = int(rng.integers(20, 39))
        else:
            deadline_ticks = int(rng.integers(16, 38))
        working_set = round(42.0 + scan_rows / 620.0, 2)
        jobs.append(
            {
                "id": f"job-{index + 1:03d}",
                "kind": kind,
                "region": region,
                "arrival": arrival,
                "road_range": [road_start, road_start + road_span],
                "tile_range": [
                    tile_x0,
                    tile_y0,
                    tile_x0 + tile_span_x,
                    tile_y0 + tile_span_y,
                ],
                "scan_rows": scan_rows,
                "deadline": arrival + deadline_ticks,
                "deadline_ticks": deadline_ticks,
                "memory_mb": working_set,
                "priority": int(rng.integers(1, 5)),
            }
        )

    jobs.append(
        {
            "id": "job-039-load-spike-probe",
            "kind": "tile_scan",
            "region": "north",
            "arrival": 76,
            "road_range": [310, 590],
            "tile_range": [12, 15, 18, 22],
            "scan_rows": 100_000,
            "deadline": 82,
            "deadline_ticks": 6,
            "memory_mb": 180.0,
            "priority": 5,
        }
    )

    invalid_jobs = [
        {
            "id": "invalid-road-open",
            "kind": "route_lookup",
            "region": "north",
            "arrival": 2,
            "road_range": [10],
            "tile_range": [2, 3, 5, 6],
            "scan_rows": 1800,
            "deadline": 24,
            "deadline_ticks": 22,
            "memory_mb": 48.0,
            "priority": 2,
        },
        {
            "id": "invalid-tile-open",
            "kind": "tile_scan",
            "region": "south",
            "arrival": 3,
            "road_range": [20, 45],
            "tile_range": [1, 2, 4],
            "scan_rows": 9200,
            "deadline": 27,
            "deadline_ticks": 24,
            "memory_mb": 60.0,
            "priority": 3,
        },
        {
            "id": "invalid-zero-rows",
            "kind": "tile_scan",
            "region": "east",
            "arrival": 4,
            "road_range": [5, 16],
            "tile_range": [2, 2, 5, 5],
            "scan_rows": 0,
            "deadline": 25,
            "deadline_ticks": 21,
            "memory_mb": 50.0,
            "priority": 1,
        },
        {
            "id": "invalid-zero-deadline",
            "kind": "route_lookup",
            "region": "west",
            "arrival": 5,
            "road_range": [100, 112],
            "tile_range": [3, 3, 4, 4],
            "scan_rows": 2100,
            "deadline": 0,
            "deadline_ticks": 0,
            "memory_mb": 45.0,
            "priority": 2,
        },
        {
            "id": "invalid-ghost-region",
            "kind": "tile_scan",
            "region": "orbital",
            "arrival": 6,
            "road_range": [50, 70],
            "tile_range": [5, 5, 8, 8],
            "scan_rows": 8500,
            "deadline": 30,
            "deadline_ticks": 24,
            "memory_mb": 55.0,
            "priority": 3,
        },
        {
            "id": "invalid-inverted-tile",
            "kind": "tile_scan",
            "region": "north",
            "arrival": 7,
            "road_range": [80, 100],
            "tile_range": [8, 9, 2, 3],
            "scan_rows": 12000,
            "deadline": 35,
            "deadline_ticks": 28,
            "memory_mb": 61.0,
            "priority": 4,
        },
    ]
    return jobs + invalid_jobs


def _make_events() -> list[dict[str, Any]]:
    return [
        {
            "id": "event-join-east-02",
            "at": 14,
            "type": "node_join",
            "node_id": "edge-east-02",
        },
        {
            "id": "event-spike-east-01",
            "at": 18,
            "type": "load_spike",
            "node_id": "edge-east-01",
            "duration": 24,
            "load_delta": 0.54,
        },
        {
            "id": "event-jitter-north-01",
            "at": 25,
            "type": "network_jitter",
            "node_id": "edge-north-01",
            "duration": 18,
            "latency_delta_ms": 72.0,
        },
        {
            "id": "event-spike-south-01",
            "at": 31,
            "type": "load_spike",
            "node_id": "edge-south-01",
            "duration": 21,
            "load_delta": 0.51,
        },
        {
            "id": "event-join-west-02",
            "at": 36,
            "type": "node_join",
            "node_id": "edge-west-02",
        },
        {
            "id": "event-fail-north-02",
            "at": 43,
            "type": "node_failure",
            "node_id": "edge-north-02",
        },
        {
            "id": "event-spike-south-02",
            "at": 47,
            "type": "load_spike",
            "node_id": "edge-south-02",
            "duration": 18,
            "load_delta": 0.48,
        },
        {
            "id": "event-jitter-west-01",
            "at": 54,
            "type": "network_jitter",
            "node_id": "edge-west-01",
            "duration": 20,
            "latency_delta_ms": 46.0,
        },
        {
            "id": "event-recover-north-02",
            "at": 70,
            "type": "node_recover",
            "node_id": "edge-north-02",
        },
        {
            "id": "event-spike-north-01",
            "at": 78,
            "type": "load_spike",
            "node_id": "edge-north-01",
            "duration": 16,
            "load_delta": 0.78,
        },
    ]


def generate_scenario(
    seed: int = DEFAULT_SEED,
    horizon_ticks: int = DEFAULT_HORIZON,
) -> dict[str, Any]:
    """Generate a deterministic scenario for a given seed and horizon."""

    if not isinstance(seed, int):
        raise TypeError("seed must be an integer")
    if horizon_ticks < 1:
        raise ValueError("horizon_ticks must be positive")
    rng = np.random.default_rng(seed)
    jobs = _make_jobs(rng)
    nodes = _make_nodes(rng, horizon_ticks)
    events = _make_events()
    return {
        "meta": {
            "seed": seed,
            "horizon_ticks": int(horizon_ticks),
            "reference_rows": 10_000,
            "target_rows_per_shard": TARGET_ROWS_PER_SHARD,
            "window_ticks": 5,
            "generator": "numpy.default_rng(seed)",
        },
        "jobs": jobs,
        "nodes": nodes,
        "events": events,
    }


def horizon_scenario_summary(scenario: dict[str, Any]) -> dict[str, Any]:
    """Small deterministic summary used in reports and tests."""

    events = scenario["events"]
    return {
        "seed": scenario["meta"]["seed"],
        "horizon_ticks": scenario["meta"]["horizon_ticks"],
        "job_count": len(scenario["jobs"]),
        "node_count": len(scenario["nodes"]),
        "event_count": len(events),
        "event_types": sorted({event["type"] for event in events}),
        "event_logical_range": [
            min((event["at"] for event in events), default=0),
            max((event["at"] for event in events), default=0),
        ],
        "load_sample_count": sum(
            len(node["load_sequence"]) for node in scenario["nodes"]
        ),
        "sample_mean_load": round(
            float(
                np.mean(
                    [
                        sample
                        for node in scenario["nodes"]
                        for sample in node["load_sequence"]
                    ]
                    or [0.0]
                )
            ),
            6,
        ),
    }
