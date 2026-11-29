"""Deterministic ticket-gate workload generator."""

from __future__ import annotations

import random
from typing import Any

from .model import REQUEST_TYPE_PRIORITY


def generate_project(
    seed: int,
    *,
    request_count: int = 60,
    entrance_count: int = 3,
    gates_per_entrance: int = 3,
    instance_count: int = 4,
    outage_count: int = 2,
) -> dict[str, Any]:
    """Generate a complete workload from one seed.

    The delay samples and outage windows in the returned object are the
    independent truth source consumed by the simulator.  No wall-clock time,
    set iteration, or process-randomized hash is used.
    """

    for name, value, minimum in (
        ("request_count", request_count, 1),
        ("entrance_count", entrance_count, 1),
        ("gates_per_entrance", gates_per_entrance, 1),
        ("instance_count", instance_count, 1),
        ("outage_count", outage_count, 0),
    ):
        if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
            raise ValueError(f"{name} 必须是大于等于 {minimum} 的整数")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed 必须是整数")

    rng = random.Random(seed)

    entrances: list[dict[str, Any]] = []
    gates: list[dict[str, Any]] = []
    for i in range(entrance_count):
        entrance_id = f"entrance-{i + 1:02d}"
        gate_ids = [
            f"gate-{i + 1:02d}-{j + 1:02d}" for j in range(gates_per_entrance)
        ]
        entrances.append(
            {
                "id": entrance_id,
                "name": f"演出场馆入口 {i + 1}",
                "gate_ids": gate_ids,
            }
        )

    instances: list[dict[str, Any]] = []
    for i in range(instance_count):
        instance_id = f"verify-{i + 1:02d}"
        instances.append(
            {
                "id": instance_id,
                "name": f"核验实例 {i + 1}",
                "weight": rng.randint(1, 9),
                "healthy": True,
            }
        )
    instance_ids = [item["id"] for item in instances]

    for i, entrance in enumerate(entrances):
        for j, gate_id in enumerate(entrance["gate_ids"]):
            gates.append(
                {
                    "id": gate_id,
                    "entrance_id": entrance["id"],
                    "instance_id": instance_ids[(i + j + rng.randrange(instance_count)) % instance_count],
                }
            )

    batch_sizes: list[int] = []
    remaining = request_count
    while remaining > 0:
        batch = min(remaining, rng.randint(2, 6))
        batch_sizes.append(batch)
        remaining -= batch

    arrival_times: list[float] = []
    current_time = round(rng.uniform(0.15, 0.45), 3)
    for batch in batch_sizes:
        for _ in range(batch):
            arrival_times.append(round(current_time, 3))
        current_time = round(current_time + rng.uniform(0.30, 1.05), 3)

    types = rng.choices(
        list(REQUEST_TYPE_PRIORITY),
        weights=[6, 2, 2],
        k=request_count,
    )
    if request_count >= 3:
        types[0] = "scan"
        types[1] = "reentry"
        types[2] = "refund"
        rng.shuffle(types)

    instance_latency_factors = {
        instance_id: rng.uniform(0.65, 1.35) for instance_id in instance_ids
    }
    requests: list[dict[str, Any]] = []
    for i in range(request_count):
        entrance = entrances[rng.randrange(len(entrances))]
        gate_id = entrance["gate_ids"][rng.randrange(len(entrance["gate_ids"]))]
        samples: dict[str, float] = {}
        for instance_id in instance_ids:
            base = rng.uniform(0.16, 0.92) * instance_latency_factors[instance_id]
            if rng.random() < 0.12:
                base += rng.uniform(1.20, 3.40)
            samples[instance_id] = round(max(0.01, base), 3)
        requests.append(
            {
                "id": f"req-{i + 1:04d}",
                "arrival_time": arrival_times[i],
                "arrival_order": i,
                "entrance_id": entrance["id"],
                "gate_id": gate_id,
                "type": types[i],
                "instance_delay_samples": samples,
            }
        )

    horizon = max(item["arrival_time"] for item in requests) + 1.0
    outages: list[dict[str, Any]] = []
    if outage_count > 0:
        for i in range(outage_count):
            instance_id = instance_ids[rng.randrange(instance_count)]
            start = round(rng.uniform(0.8, max(0.9, horizon - 0.8)), 3)
            duration = round(rng.uniform(0.35, 1.65), 3)
            outages.append(
                {
                    "id": f"outage-{i + 1:03d}",
                    "instance_id": instance_id,
                    "start_time": start,
                    "end_time": round(start + duration, 3),
                    "reason": "transient_disconnect",
                }
            )
        outages.sort(key=lambda item: (item["start_time"], item["instance_id"], item["id"]))

    return {
        "schema_version": 1,
        "name": f"场馆票务代理工程 seed={seed}",
        "seed": seed,
        "generator": {
            "request_count": request_count,
            "entrance_count": entrance_count,
            "gates_per_entrance": gates_per_entrance,
            "instance_count": instance_count,
            "outage_count": outage_count,
        },
        "request_type_priorities": dict(REQUEST_TYPE_PRIORITY),
        "entrances": entrances,
        "gates": gates,
        "instances": instances,
        "reuse_policy": {
            "max_idle_connections": 3,
            "max_concurrent_per_connection": 2,
            "idle_timeout_seconds": 1.5,
            "verify_deadline_seconds": 3.0,
            "reroute_penalty_seconds": 0.75,
        },
        "requests": requests,
        "outage_events": outages,
    }

