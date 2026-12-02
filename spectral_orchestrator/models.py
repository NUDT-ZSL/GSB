from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True, frozen=True)
class MemberDeclaration:
    member_id: str
    instrument_type: str
    step_samples: int
    gpu_quota_mb: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "member_id": self.member_id,
            "instrument_type": self.instrument_type,
            "step_samples": self.step_samples,
            "gpu_quota_mb": self.gpu_quota_mb,
        }


@dataclass(slots=True, frozen=True)
class DeviceDeclaration:
    device_id: str
    instrument_type: str
    gpu_capacity_mb: int
    max_step_samples: int
    online: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "instrument_type": self.instrument_type,
            "gpu_capacity_mb": self.gpu_capacity_mb,
            "max_step_samples": self.max_step_samples,
            "online": self.online,
        }


@dataclass(slots=True, frozen=True)
class EventRecord:
    event_id: str
    logical_time: int
    event_type: str
    device_id: str
    steps_after_event: int
    instrument_type: str | None = None
    gpu_capacity_mb: int | None = None
    max_step_samples: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "event_id": self.event_id,
            "logical_time": self.logical_time,
            "type": self.event_type,
            "device_id": self.device_id,
            "steps_after_event": self.steps_after_event,
        }
        if self.instrument_type is not None:
            payload["instrument_type"] = self.instrument_type
        if self.gpu_capacity_mb is not None:
            payload["gpu_capacity_mb"] = self.gpu_capacity_mb
        if self.max_step_samples is not None:
            payload["max_step_samples"] = self.max_step_samples
        return payload


@dataclass(slots=True)
class ValidationOutcome:
    members: list[MemberDeclaration] = field(default_factory=list)
    devices: list[DeviceDeclaration] = field(default_factory=list)
    rejections: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class LoadedInputs:
    members: list[dict[str, Any]]
    devices: list[dict[str, Any]]
    events: list[EventRecord]
    sample_stream: list[dict[str, Any]]
    fingerprints: dict[str, str]

