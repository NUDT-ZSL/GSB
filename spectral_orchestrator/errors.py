from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CODES: dict[int, str] = {
    1001: "INPUT_FILE_MISSING",
    1002: "INPUT_JSON_INVALID",
    1003: "INPUT_MANIFEST_MISMATCH",
    1004: "SAMPLE_STREAM_POSITION_INVALID",
    1005: "SAMPLE_STREAM_INDEX_INVALID",
    1006: "EVENT_ORDER_INVALID",
    2001: "DUPLICATE_MEMBER_ID",
    2002: "MEMBER_INSTRUMENT_TYPE_UNKNOWN",
    2003: "MEMBER_QUOTA_EXCEEDS_TYPE_CAPACITY",
    2004: "MEMBER_QUOTA_INVALID",
    2005: "MEMBER_STEP_SAMPLES_INVALID",
    2006: "MEMBER_STEP_EXCEEDS_TYPE_LIMIT",
    2007: "MEMBER_ID_INVALID",
    2101: "DEVICE_ID_INVALID",
    2102: "DUPLICATE_DEVICE_ID",
    2103: "DEVICE_CAPACITY_INVALID",
    2104: "DEVICE_STEP_LIMIT_INVALID",
    2105: "DEVICE_TYPE_INVALID",
    3001: "EVENT_SEQUENCE_MISMATCH",
    3002: "EVENT_NOT_FOUND",
    3003: "DEVICE_NOT_FOUND",
    3004: "DEVICE_ALREADY_ONLINE",
    3005: "DEVICE_JOIN_INVALID",
    3006: "SAMPLE_STREAM_EXHAUSTED",
    3007: "NO_PENDING_EVENT",
    3008: "CHECKPOINT_MEMBER_SET_MISMATCH",
    4001: "CHECKPOINT_SCHEMA_UNSUPPORTED",
    4002: "CHECKPOINT_INTEGRITY_FAILED",
    5001: "INPUT_CHANGED_SINCE_CHECKPOINT",
    6001: "REQUEST_INVALID",
    9000: "INTERNAL_ERROR",
}


@dataclass(slots=True)
class BusinessError(Exception):
    error_code: int
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    @property
    def symbolic_code(self) -> str:
        return ERROR_CODES.get(self.error_code, "UNKNOWN_ERROR")

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error_code": self.error_code,
            "error_name": self.symbolic_code,
            "message": self.message,
            "details": self.details,
        }

