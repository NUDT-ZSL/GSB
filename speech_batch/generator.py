"""Fixed-seed deterministic sample event generator."""

from __future__ import annotations

import random
from decimal import Decimal
from typing import Any

from .config import SchedulerConfig
from .util import json_number


def _round_half(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.1")))


def generate_events(seed: int = 2026, count: int = 48, window_length: int = 10) -> list[dict[str, Any]]:
    """Generate a repeatable stream with short/long mixing and priority inversions."""
    rng = random.Random(seed)
    events: list[dict[str, Any]] = []
    horizons = max(5, (count + 5) // 6)
    for index in range(count):
        window_index = index % horizons
        window_start = window_index * window_length
        arrival = window_start + rng.randrange(0, max(1, window_length))

        bucket = rng.random()
        if bucket < 0.36:
            duration = _round_half(rng.uniform(0.8, 3.2))
        elif bucket < 0.72:
            duration = _round_half(rng.uniform(3.5, 7.5))
        else:
            duration = _round_half(rng.uniform(7.8, 11.8))

        text_length = max(1, int(round(duration * rng.uniform(5.0, 9.0))))

        # Every fourth job deliberately reverses duration and priority: short/high, long/low.
        if index % 4 == 1:
            priority = rng.randint(8, 10) if duration <= 3.2 else rng.randint(1, 3)
        else:
            priority = rng.randint(1, 10)

        events.append(
            {
                "job_id": f"J{index + 1:04d}",
                "arrival_time": arrival,
                "audio_duration": duration,
                "target_text_length": text_length,
                "priority": priority,
            }
        )
    return events


def inject_bad_samples(
    events: list[dict[str, Any]],
    config: SchedulerConfig,
) -> list[dict[str, Any]]:
    """Append repeatable malformed records for validation demonstrations."""
    augmented = list(events)
    base = len(augmented) + 1
    if config.cost_unit_price > 0:
        theoretical_breach = config.cost_limit / config.cost_unit_price + Decimal("1")
    else:
        theoretical_breach = config.cost_limit + Decimal("1")
    augmented.extend(
        [
            {
                "job_id": f"BAD{base:04d}",
                "arrival_time": 1,
                "audio_duration": -2,
                "target_text_length": 10,
                "priority": 5,
            },
            {
                "job_id": f"BAD{base + 1:04d}",
                "arrival_time": -3,
                "audio_duration": 2,
                "target_text_length": 12,
                "priority": 5,
            },
            {
                "job_id": f"BAD{base + 2:04d}",
                "arrival_time": 4,
                "audio_duration": json_number(theoretical_breach),
                "target_text_length": 40,
                "priority": 6,
            },
        ]
    )
    return augmented
