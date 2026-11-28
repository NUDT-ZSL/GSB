"""Business errors with stable machine-readable codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    """A deterministic, user-facing error.

    ``exit_code`` is intentionally part of the error so the CLI can distinguish
    malformed input from a valid input that cannot be scheduled.
    """

    code: str
    message: str
    shard_id: str | None = None
    device_id: str | None = None
    path: str | None = None
    details: dict[str, Any] = field(default_factory=dict)
    exit_code: int = 2

    def __post_init__(self) -> None:
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.shard_id is not None:
            payload["shard_id"] = self.shard_id
        if self.device_id is not None:
            payload["device_id"] = self.device_id
        if self.path is not None:
            payload["path"] = self.path
        if self.details:
            payload["details"] = self.details
        return payload


def validation_error(
    code: str,
    message: str,
    *,
    shard_id: str | None = None,
    device_id: str | None = None,
    path: str | None = None,
    details: dict[str, Any] | None = None,
) -> BusinessError:
    return BusinessError(
        code=code,
        message=message,
        shard_id=shard_id,
        device_id=device_id,
        path=path,
        details=details or {},
        exit_code=2,
    )
