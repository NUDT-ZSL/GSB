from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DispatchInstruction:
    instruction_id: str
    event_seq: int
    pipeline_section: str
    station_code: str
    action_type: str
    target_flow_m3h: int
    effective_at: str
    operator: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "instruction_id": self.instruction_id,
            "event_seq": self.event_seq,
            "pipeline_section": self.pipeline_section,
            "station_code": self.station_code,
            "action_type": self.action_type,
            "target_flow_m3h": self.target_flow_m3h,
            "effective_at": self.effective_at,
            "operator": self.operator,
        }

    def event_payload(self) -> dict[str, Any]:
        payload = self.to_dict()
        payload["event_type"] = "输送指令"
        return payload


@dataclass(frozen=True)
class StationReceipt:
    instruction_id: str
    event_seq: int
    station_code: str
    exec_result: str
    received_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "instruction_id": self.instruction_id,
            "event_seq": self.event_seq,
            "station_code": self.station_code,
            "exec_result": self.exec_result,
            "received_at": self.received_at,
        }


@dataclass(frozen=True)
class DeliveryResult:
    accepted: bool
    receipt: dict[str, Any] | None
    detail: str
