"""Deterministic local scenario catalog."""

from __future__ import annotations

import copy
from typing import Any


def _consumer(
    *,
    initial_concurrency: int,
    min_concurrency: int,
    max_concurrency: int,
    initial_batch: int,
    min_batch: int,
    max_batch: int,
    processing_limit: int,
    drain_target_ticks: int,
    schedule: list[dict[str, int]] | None = None,
) -> dict[str, Any]:
    return {
        "initial_concurrency": initial_concurrency,
        "min_concurrency": min_concurrency,
        "max_concurrency": max_concurrency,
        "initial_batch": initial_batch,
        "min_batch": min_batch,
        "max_batch": max_batch,
        "processing_limit": processing_limit,
        "drain_target_ticks": drain_target_ticks,
        "processing_limit_schedule": schedule or [],
    }


def _control(
    capacity: int,
    *,
    hysteresis_ticks: int,
    drop_watermark_ratio: float,
    drop_target_ratio: float,
    recovery_ratio: float,
) -> dict[str, Any]:
    return {
        "capacity": capacity,
        "hysteresis_ticks": hysteresis_ticks,
        "drop_watermark_ratio": drop_watermark_ratio,
        "drop_target_ratio": drop_target_ratio,
        "recovery_ratio": recovery_ratio,
    }


def _topic(
    *,
    topic: str,
    kind: str,
    baseline_rate: float,
    bursts: list[dict[str, Any]],
    level_weights: dict[str, float],
    payload_min: int,
    payload_max: int,
    capacity: int,
    consumer: dict[str, Any],
    control: dict[str, Any],
) -> dict[str, Any]:
    return {
        "topic": topic,
        "kind": kind,
        "capacity": capacity,
        "arrival_model": {
            "baseline_rate_per_tick": baseline_rate,
            "bursts": bursts,
        },
        "level_weights": level_weights,
        "payload_bytes": {"min": payload_min, "max": payload_max},
        "consumer": consumer,
        "control": control,
    }


LEVELS = {"info": 1, "warning": 2, "major": 3, "critical": 4}


_BASE_TOPICS = [
    _topic(
        topic="plant-a/inverter/telemetry",
        kind="inverter_telemetry",
        baseline_rate=2.4,
        bursts=[],
        level_weights={"info": 74, "warning": 22, "major": 3.5, "critical": 0.5},
        payload_min=180,
        payload_max=420,
        capacity=2200,
        consumer=_consumer(
            initial_concurrency=2,
            min_concurrency=1,
            max_concurrency=10,
            initial_batch=8,
            min_batch=4,
            max_batch=40,
            processing_limit=320,
            drain_target_ticks=7,
        ),
        control=_control(
            capacity=2200,
            hysteresis_ticks=4,
            drop_watermark_ratio=0.90,
            drop_target_ratio=0.78,
            recovery_ratio=0.65,
        ),
    ),
    _topic(
        topic="plant-a/grid/protection-alarms",
        kind="protection_alarm",
        baseline_rate=0.18,
        bursts=[],
        level_weights={"critical": 1.0},
        payload_min=320,
        payload_max=640,
        capacity=400,
        consumer=_consumer(
            initial_concurrency=1,
            min_concurrency=1,
            max_concurrency=6,
            initial_batch=4,
            min_batch=4,
            max_batch=24,
            processing_limit=96,
            drain_target_ticks=6,
        ),
        control=_control(
            capacity=400,
            hysteresis_ticks=4,
            drop_watermark_ratio=0.90,
            drop_target_ratio=0.80,
            recovery_ratio=0.70,
        ),
    ),
]


def _inspection_topic(
    *,
    bursts: list[dict[str, Any]],
    schedule: list[dict[str, int]] | None = None,
    capacity: int,
    max_concurrency: int,
    max_batch: int,
    processing_limit: int,
) -> dict[str, Any]:
    return _topic(
        topic="plant-a/inspection/image-events",
        kind="inspection_event",
        baseline_rate=3.2,
        bursts=bursts,
        level_weights={"info": 72, "warning": 20, "major": 6, "critical": 2},
        payload_min=900,
        payload_max=2600,
        capacity=capacity,
        consumer=_consumer(
            initial_concurrency=2,
            min_concurrency=1,
            max_concurrency=max_concurrency,
            initial_batch=8,
            min_batch=4,
            max_batch=max_batch,
            processing_limit=processing_limit,
            drain_target_ticks=8,
            schedule=schedule,
        ),
        control=_control(
            capacity=capacity,
            hysteresis_ticks=4,
            drop_watermark_ratio=0.90,
            drop_target_ratio=0.76,
            recovery_ratio=0.62,
        ),
    )


_SCENARIOS: dict[str, dict[str, Any]] = {
    "inspection_burst": {
        "schema_version": "1.0",
        "scenario": "inspection_burst",
        "seed": 20261205,
        "horizon_ticks": 120,
        "event_levels": LEVELS,
        "highest_level": "critical",
        "topics": [
            copy.deepcopy(_BASE_TOPICS[0]),
            copy.deepcopy(_BASE_TOPICS[1]),
            _inspection_topic(
                bursts=[
                    {
                        "start_tick": 28,
                        "end_tick": 43,
                        "rate_per_tick": 210,
                        "label": "inspection_image_batch",
                    }
                ],
                capacity=2400,
                max_concurrency=14,
                max_batch=56,
                processing_limit=700,
            ),
        ],
    },
    "consumer_decline": {
        "schema_version": "1.0",
        "scenario": "consumer_decline",
        "seed": 20261206,
        "horizon_ticks": 150,
        "event_levels": LEVELS,
        "highest_level": "critical",
        "topics": [
            copy.deepcopy(_BASE_TOPICS[0]),
            copy.deepcopy(_BASE_TOPICS[1]),
            _inspection_topic(
                bursts=[
                    {
                        "start_tick": 42,
                        "end_tick": 63,
                        "rate_per_tick": 300,
                        "label": "inspection_image_batch",
                    }
                ],
                schedule=[
                    {"tick": 52, "processing_limit": 120},
                    {"tick": 78, "processing_limit": 260},
                    {"tick": 112, "processing_limit": 700},
                ],
                capacity=2100,
                max_concurrency=16,
                max_batch=64,
                processing_limit=760,
            ),
        ],
    },
}


def scenario_names() -> tuple[str, ...]:
    return tuple(_SCENARIOS)


def get_scenario(name: str) -> dict[str, Any]:
    try:
        return copy.deepcopy(_SCENARIOS[name])
    except KeyError as exc:
        raise KeyError(f"unknown scenario {name!r}") from exc

