from __future__ import annotations

from typing import Any

from speech_batch.config import build_config


def config(**overrides: Any):
    values = {
        "window_length": 10,
        "capacity": 4,
        "cost_unit_price": 1,
        "cost_limit": 120,
        "cost_tolerance": "0.000001",
        "drain_windows": 2,
        "max_split_children": 2,
    }
    values.update(overrides)
    return build_config(values)


def event(
    job_id: str,
    arrival: Any,
    duration: Any,
    text: Any = 20,
    priority: Any = 5,
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "arrival_time": arrival,
        "audio_duration": duration,
        "target_text_length": text,
        "priority": priority,
    }

