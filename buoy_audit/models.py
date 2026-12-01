"""Shared data types and constants."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


CHANNELS = ("wind_speed", "wave_height", "visibility", "sensor_status")
DIRECTIONS = ("up", "down", "steady", "unknown")
MAGNITUDES = ("none", "mild", "strong")
VERDICTS = ("entailment", "neutral", "contradiction")

CHANNEL_LABELS = {
    "wind_speed": "风速",
    "wave_height": "浪高",
    "visibility": "能见度",
    "sensor_status": "传感器状态",
}

DIRECTION_LABELS = {
    "up": "上升",
    "down": "下降",
    "steady": "持平",
    "unknown": "未说明方向",
}

MAGNITUDE_LABELS = {
    "none": "未说明量级",
    "mild": "小幅",
    "strong": "显著",
}

VERDICT_LABELS = {
    "entailment": "蕴含",
    "neutral": "中性",
    "contradiction": "矛盾",
}


@dataclass
class Statement:
    """A structured measurement claim extracted from one log sentence."""

    channel: str
    direction: str
    magnitude: str
    negated: bool
    sustained: bool
    speculative: bool
    needs_history: bool
    has_magnitude_modifier: bool
    span_start: int
    span_end: int
    snippet: str
    channel_mention: str
    trigger: str
    modifiers: list[str] = field(default_factory=list)
    modifier_scope: str | None = None
    negation_scope: str | None = None
    polarity: str = "positive"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ChannelEvidence:
    """Aggregate readings and comparability for one claim channel."""

    channel: str
    comparable: bool
    reason_code: str | None
    reason: str | None
    sample_count: int
    coverage: float
    baseline_mean: float | None
    baseline_min: float | None
    baseline_max: float | None
    endpoint_mean: float | None
    endpoint_min: float | None
    endpoint_max: float | None
    interval_min: float | None
    interval_max: float | None
    delta: float | None
    relative_change_pct: float | None
    direction: str | None
    magnitude: str | None
    sustained: bool | None
    unit: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BusinessError(Exception):
    """A row-level validation failure that must not stop the whole batch."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}
