from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class WheelConfig:
    slots: int
    tick_minutes: int
    start_minute: int = 0
    initial_pointer: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "slots": self.slots,
            "tick_minutes": self.tick_minutes,
            "start_minute": self.start_minute,
            "initial_pointer": self.initial_pointer,
        }


@dataclass(frozen=True)
class PreparedEvent:
    event_id: str
    event_type: str
    logical_minute: int
    station_id: str
    sensor_id: str
    event_order: int
    alarm_id: str | None = None
    target_alarm_id: str | None = None
    delay_minutes: int | None = None
    threshold_m: float | None = None
    reading_m: float | None = None
    reason: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_alarm(self) -> bool:
        return self.event_type == "OVERLIMIT"

    @property
    def is_cancel(self) -> bool:
        return self.event_type == "CANCEL"

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "logical_minute": self.logical_minute,
            "station_id": self.station_id,
            "sensor_id": self.sensor_id,
            "event_order": self.event_order,
        }
        if self.alarm_id is not None:
            result["alarm_id"] = self.alarm_id
        if self.target_alarm_id is not None:
            result["target_alarm_id"] = self.target_alarm_id
        if self.delay_minutes is not None:
            result["delay_minutes"] = self.delay_minutes
        if self.threshold_m is not None:
            result["threshold_m"] = self.threshold_m
        if self.reading_m is not None:
            result["reading_m"] = self.reading_m
        if self.reason is not None:
            result["reason"] = self.reason
        return result


@dataclass
class WheelMessage:
    alarm_id: str
    source_event_id: str
    station_id: str
    sensor_id: str
    created_minute: int
    due_minute: int
    delay_minutes: int
    slot: int
    rounds: int
    insert_seq: int
    status: str = "PENDING"
    wheel_active: bool = True
    delivered_minute: int | None = None
    cancel_event_id: str | None = None
    canceled_minute: int | None = None
    formula: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "alarm_id": self.alarm_id,
            "source_event_id": self.source_event_id,
            "station_id": self.station_id,
            "sensor_id": self.sensor_id,
            "created_minute": self.created_minute,
            "due_minute": self.due_minute,
            "delay_minutes": self.delay_minutes,
            "slot": self.slot,
            "rounds": self.rounds,
            "insert_seq": self.insert_seq,
            "status": self.status,
            "wheel_active": self.wheel_active,
            "delivered_minute": self.delivered_minute,
            "cancel_event_id": self.cancel_event_id,
            "canceled_minute": self.canceled_minute,
            "formula": self.formula,
        }


@dataclass
class EngineState:
    config: WheelConfig
    current_minute: int
    pointer: int
    messages: dict[str, WheelMessage]
    next_insert_seq: int = 1
    next_step_seq: int = 1
    next_judgment_seq: int = 1
    next_delivery_seq: int = 1
    next_cancel_seq: int = 1
    next_processing_seq: int = 1

    def current_step(self) -> int:
        return (self.current_minute - self.config.start_minute) // self.config.tick_minutes

