"""Deterministic sample-project generator for the offline autoscaling kernel."""

from __future__ import annotations

import random
from typing import Any, Dict, List


DEFAULT_SEED = 20261130


def generate_project(seed: int = DEFAULT_SEED) -> Dict[str, Any]:
    """Return a reproducible hotel-inference workload project."""

    rng = random.Random(seed)
    stores = [
        {"store_id": "hotel-sh-01", "name": "上海外滩店", "city": "上海"},
        {"store_id": "hotel-bj-02", "name": "北京国贸店", "city": "北京"},
        {"store_id": "hotel-gz-03", "name": "广州珠江店", "city": "广州"},
        {"store_id": "hotel-sz-04", "name": "深圳湾店", "city": "深圳"},
    ]
    services = [
        {
            "service_id": "demand-forecast",
            "name": "住客需求预测",
            "spec": "gpu.small",
            "concurrency_limit": 4,
            "recent_completion_ms": 8000,
            "min_replicas": 1,
            "max_replicas": 6,
        },
        {
            "service_id": "room-pricing",
            "name": "客房定价推理",
            "spec": "gpu.small",
            "concurrency_limit": 3,
            "recent_completion_ms": 5000,
            "min_replicas": 1,
            "max_replicas": 6,
        },
    ]
    replicas = [
        {
            "replica_id": "demand-forecast-r001",
            "service_id": "demand-forecast",
            "spec": "gpu.small",
            "status": "ready",
            "created_at_ms": 0,
            "ready_at_ms": 0,
            "recent_completion_ms": 8400,
        },
        {
            "replica_id": "demand-forecast-r002",
            "service_id": "demand-forecast",
            "spec": "gpu.small",
            "status": "ready",
            "created_at_ms": 0,
            "ready_at_ms": 0,
            "recent_completion_ms": 7800,
        },
        {
            "replica_id": "room-pricing-r001",
            "service_id": "room-pricing",
            "spec": "gpu.small",
            "status": "ready",
            "created_at_ms": 0,
            "ready_at_ms": 0,
            "recent_completion_ms": 4600,
        },
        {
            "replica_id": "room-pricing-r002",
            "service_id": "room-pricing",
            "spec": "gpu.small",
            "status": "ready",
            "created_at_ms": 0,
            "ready_at_ms": 0,
            "recent_completion_ms": 5200,
        },
        {
            "replica_id": "room-pricing-r003",
            "service_id": "room-pricing",
            "spec": "gpu.small",
            "status": "starting",
            "created_at_ms": 0,
            "ready_at_ms": 30000,
            "recent_completion_ms": 5800,
        },
    ]

    demand_profile = [0.62, 0.78, 1.00, 1.08, 1.18, 1.12, 1.02, 0.88, 0.78, 0.68, 0.58, 0.52]
    pricing_profile = [0.68, 0.82, 0.98, 1.05, 1.16, 1.10, 1.00, 0.90, 0.80, 0.70, 0.60, 0.54]
    demand_base = {
        "hotel-sh-01": 7,
        "hotel-bj-02": 8,
        "hotel-gz-03": 6,
        "hotel-sz-04": 8,
    }
    pricing_base = {
        "hotel-sh-01": 7,
        "hotel-bj-02": 8,
        "hotel-gz-03": 6,
        "hotel-sz-04": 7,
    }
    window_ms = 30_000
    window_count = 12
    requests: List[Dict[str, Any]] = []
    sequence = 0

    for window_index in range(window_count):
        start = window_index * window_ms
        for store in stores:
            store_id = store["store_id"]
            for service_id, base_counts, profile in (
                ("demand-forecast", demand_base, demand_profile),
                ("room-pricing", pricing_base, pricing_profile),
            ):
                count = max(2, int(round(base_counts[store_id] * profile[window_index])))
                for item_index in range(count):
                    # Small slot cardinality deliberately creates short bursts:
                    # the first C requests enter concurrency slots and the rest
                    # queue behind the service's recent completion latency.
                    slot_ms = rng.randrange(0, 9) * 1000
                    arrival_ms = start + slot_ms
                    if item_index == count - 1 and window_index < window_count - 1:
                        arrival_ms = start + 29_000
                    if service_id == "demand-forecast":
                        deadline_ms = rng.randrange(9_000, 14_001)
                    else:
                        deadline_ms = rng.randrange(7_000, 12_001)
                    sample_count = rng.randrange(1, 9)
                    sequence += 1
                    requests.append(
                        {
                            "request_id": f"req-{sequence:05d}",
                            "store_id": store_id,
                            "service_id": service_id,
                            "arrival_ms": arrival_ms,
                            "sample_count": sample_count,
                            "deadline_latency_ms": deadline_ms,
                        }
                    )

    requests.sort(
        key=lambda item: (
            item["arrival_ms"],
            item["service_id"],
            item["store_id"],
            item["request_id"],
        )
    )
    for index, request in enumerate(requests, start=1):
        request["request_id"] = f"req-{index:05d}"

    promotions = [
        {
            "event_id": "promo-bj-spring",
            "kind": "promotion",
            "store_id": "hotel-bj-02",
            "service_id": "demand-forecast",
            "start_ms": 60_000,
            "end_ms": 180_000,
            "multiplier": 1.85,
        },
        {
            "event_id": "promo-gz-expo",
            "kind": "promotion",
            "store_id": "hotel-gz-03",
            "service_id": "room-pricing",
            "start_ms": 90_000,
            "end_ms": 210_000,
            "multiplier": 2.15,
        },
        {
            "event_id": "holiday-sz-autumn",
            "kind": "holiday",
            "store_id": "hotel-sz-04",
            "service_id": "demand-forecast",
            "start_ms": 210_000,
            "end_ms": 270_000,
            "multiplier": 1.45,
        },
    ]

    project: Dict[str, Any] = {
        "schema_version": 1,
        "description": (
            "Deterministic hotel inference-demand and replica-ledger sample. "
            "Request arrivals are base demand; promotion multipliers affect the "
            "forward capacity forecast used at scaling decision points."
        ),
        "config": {
            "seed": seed,
            "window_seconds": 30,
            "horizon_seconds": 360,
            "warmup_seconds": 60,
            "scale_out_cooldown_seconds": 90,
            "scale_in_protection_seconds": 90,
            "target_utilization": 0.70,
            "min_replicas": 1,
            "max_replicas": 6,
            "lookahead_windows": 2,
        },
        "stores": stores,
        "services": services,
        "replicas": replicas,
        "requests": requests,
        "promotions": promotions,
        "anomalies": {
            "cancelled_requests": [
                {
                    "request_id": "req-00003",
                    "cancel_at_ms": 0,
                    "reason": "guest_cancelled_before_dispatch",
                },
                {
                    "request_id": "req-00018",
                    "cancel_at_ms": 90_000,
                    "reason": "late_cancel_after_dispatch",
                },
            ],
            "replica_start_failures": [
                {
                    "replica_id": "room-pricing-r003",
                    "service_id": "room-pricing",
                    "at_ms": 12_000,
                    "reason": "simulated_image_pull_failure",
                }
            ],
            "migration_target_full": [
                {
                    "service_id": "room-pricing",
                    "at_ms": 270_000,
                    "reason": "simulated_replica_group_capacity_guard",
                }
            ],
        },
        "incremental_update": {
            "operation": "upsert",
            "event": {
                "event_id": "promo-sz-roadshow",
                "kind": "promotion",
                "store_id": "hotel-sz-04",
                "service_id": "demand-forecast",
                "start_ms": 120_000,
                "end_ms": 240_000,
                "multiplier": 2.20,
            },
        },
    }
    return project
