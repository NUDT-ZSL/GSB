from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
from typing import Any


@dataclass
class BusinessError(Exception):
    """A validation or parameter-domain error with a stable business code."""

    code: str
    message: str
    patch_id: str | None = None
    field: str | None = None
    allowed: Any = None
    details: dict[str, Any] = dataclass_field(default_factory=dict)

    def __str__(self) -> str:
        location = []
        if self.patch_id is not None:
            location.append(f"patch={self.patch_id}")
        if self.field is not None:
            location.append(f"field={self.field}")
        if self.allowed is not None:
            location.append(f"allowed={self.allowed}")
        prefix = f"{self.code}: {self.message}"
        return prefix + (f" [{', '.join(location)}]" if location else "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "patch_id": self.patch_id,
            "field": self.field,
            "allowed": self.allowed,
            "details": self.details,
        }
