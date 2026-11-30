"""Business errors and stable error codes used by the CLI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CODES = {
    "PF-001": "input format error",
    "PF-002": "category mapping failure",
    "PF-003": "instance mask out of bounds",
    "PF-004": "semantic probability shape mismatch",
    "PF-005": "invalid instance payload",
    "PF-006": "output directory is not empty",
    "PF-007": "category space is inconsistent",
}


@dataclass
class BusinessError(Exception):
    """A recoverable, frame-scoped business error.

    Recoverable errors are reported on stderr and recorded in ``errors.json``.
    The current frame is never committed to the output directory.
    """

    code: str
    message: str
    source: str = "unknown"
    frame_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.code not in ERROR_CODES:
            raise ValueError(f"unknown business error code: {self.code}")
        super().__init__(self.message)

    def stderr_line(self) -> str:
        parts = [self.code]
        if self.frame_id is not None:
            parts.append(f"frame={self.frame_id}")
        parts.append(f"source={self.source}")
        parts.append(self.message)
        return " ".join(parts)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "source": self.source,
            "frame_id": self.frame_id,
            "details": self.details,
        }
