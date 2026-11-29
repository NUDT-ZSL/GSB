"""Request model shared by the generator, scheduler and CLI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Request:
    request_id: str
    domain: str
    dataset_id: str
    field_digest: str
    input_length: int
    arrival_time: int
    expected_output_length: int
    deadline_level: int
    deadline_time: int
    origin: str = "stream"

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "domain": self.domain,
            "dataset_id": self.dataset_id,
            "field_digest": self.field_digest,
            "input_length": self.input_length,
            "arrival_time": self.arrival_time,
            "expected_output_length": self.expected_output_length,
            "deadline_level": self.deadline_level,
            "deadline_time": self.deadline_time,
            "origin": self.origin,
        }


def request_from_dict(raw: dict[str, Any]) -> Request:
    required = (
        "request_id",
        "domain",
        "dataset_id",
        "field_digest",
        "input_length",
        "arrival_time",
        "expected_output_length",
        "deadline_level",
        "deadline_time",
    )
    missing = [field for field in required if field not in raw]
    if missing:
        raise ValueError(f"请求缺少字段: {', '.join(missing)}")
    return Request(
        request_id=str(raw["request_id"]),
        domain=str(raw["domain"]),
        dataset_id=str(raw["dataset_id"]),
        field_digest=str(raw["field_digest"]),
        input_length=int(raw["input_length"]),
        arrival_time=int(raw["arrival_time"]),
        expected_output_length=int(raw["expected_output_length"]),
        deadline_level=int(raw["deadline_level"]),
        deadline_time=int(raw["deadline_time"]),
        origin=str(raw.get("origin", "stream")),
    )
