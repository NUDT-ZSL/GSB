"""紧急度分值计算与可解释排序键。

分值公式（全部为确定性整数时刻 + 固定参数）：

    distance   = release_time - occur_time          # 距航班放行的逻辑分钟数
    proximity  = clamp((approach_window - distance) / approach_window, 0, 1)
    time_factor = 1 + urgency_boost * proximity     # 临近放行单调增大
    urgency    = base_weight * time_factor

放行时刻越临近（distance 越小），proximity 与 urgency 单调不减；
事件发生在放行之后（distance <= 0）时取最大临近因子。
"""

from __future__ import annotations

from typing import Any

from .model import AppConfig, Event, EventTypeSpec


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def urgency_components(
    event: Event,
    type_spec: EventTypeSpec,
    release_time: int,
    config: AppConfig,
) -> dict[str, Any]:
    distance = release_time - event.occur_time
    window = config.approach_window_minutes
    proximity = clamp((window - distance) / float(window), 0.0, 1.0)
    time_factor = 1.0 + config.urgency_boost * proximity
    urgency = round(type_spec.base_weight * time_factor, 6)
    return {
        "base_weight": type_spec.base_weight,
        "priority": type_spec.priority,
        "preempt": type_spec.preempt,
        "release_time": release_time,
        "occur_time": event.occur_time,
        "distance_minutes": distance,
        "approach_window_minutes": window,
        "proximity": round(proximity, 6),
        "time_factor": round(time_factor, 6),
        "urgency": urgency,
        "formula": "urgency = base_weight * (1 + boost * clamp((W - (release - occur)) / W, 0, 1))",
    }


def rank_sort_key(urgency: float, occur_time: int, event_id: str) -> tuple[float, int, str]:
    """同一班组内的全序排序键：紧急度降序，发生时刻升序，事件ID升序。"""
    return (-urgency, occur_time, event_id)


def sort_basis_text(components: dict[str, Any], event_id: str, occur_time: int) -> str:
    return (
        f"urgency={components['urgency']:.3f} "
        f"(base_weight={components['base_weight']:g} × time_factor={components['time_factor']:.3f}; "
        f"distance={components['distance_minutes']}min, proximity={components['proximity']:.3f}); "
        f"同分 tie-break: occur_time={occur_time} 升序, event_id={event_id} 升序"
    )
