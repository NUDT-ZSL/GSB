from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    """A machine-readable business failure that never hides the input field."""

    code: str
    field: str
    message: str
    sample_id: str | None = None
    round_no: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        location = []
        if self.sample_id is not None:
            location.append(f"sample_id={self.sample_id}")
        if self.round_no is not None:
            location.append(f"round={self.round_no}")
        suffix = f" ({', '.join(location)})" if location else ""
        return f"{self.code} field={self.field}: {self.message}{suffix}"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["exception"] = self.__class__.__name__
        return payload
