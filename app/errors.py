from __future__ import annotations

from typing import Any


REPLICA_FIELD_MISSING = 1001
REPLICA_WEIGHT_NON_POSITIVE = 1002
REPLICA_FIELD_INVALID = 1003
REPLICA_DUPLICATE_ID = 1004

DEVICE_FIELD_MISSING = 2001
DEVICE_TIME_SLICE_CAPACITY_INVALID = 2002
DEVICE_MEMORY_CAPACITY_INVALID = 2003
DEVICE_DUPLICATE_ID = 2004
DEVICE_NOT_FOUND = 2005
DEVICE_FIELD_INVALID = 2006

EVENT_STREAM_INVALID = 2101
EVENT_TICK_INVALID = 2102
EVENT_REPLICA_NOT_FOUND = 2103

CAPACITY_VIOLATION = 3001
REFERENCE_MISMATCH = 4001

LEDGER_VERSION_CONFLICT = 5001
LEDGER_VERSION_NOT_FOUND = 5002
LEDGER_READ_ERROR = 5003


class BusinessError(Exception):
    def __init__(
        self,
        code: int,
        message: str,
        replica_id: str | None = None,
        device_id: str | None = None,
        tick: int | None = None,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.replica_id = replica_id
        self.device_id = device_id
        self.tick = tick
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.replica_id is not None:
            result["replica_id"] = self.replica_id
        if self.device_id is not None:
            result["device_id"] = self.device_id
        if self.tick is not None:
            result["tick"] = self.tick
        if self.details:
            result["details"] = self.details
        return result


class ValidationError(Exception):
    def __init__(self, errors: list[BusinessError]):
        self.errors = errors
        super().__init__("; ".join(f"{e.code}: {e.message}" for e in errors))

    @property
    def primary_code(self) -> int:
        return self.errors[0].code if self.errors else 0


class CapacityViolationError(Exception):
    def __init__(self, violations: list[dict[str, Any]]):
        self.violations = violations
        super().__init__(
            f"capacity violation at tick {violations[0]['tick']}"
            if violations
            else "capacity violation"
        )

