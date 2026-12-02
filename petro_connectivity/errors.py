from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PetroError(Exception):
    code: str
    message: str
    field_name: str | None = None
    allowed: Any = None
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        if self.field_name:
            return f"{self.code}: {self.message} (field: {self.field_name})"
        return f"{self.code}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.field_name is not None:
            error["field"] = self.field_name
        if self.allowed is not None:
            error["allowed"] = self.allowed
        if self.details:
            error["details"] = self.details
        return {"ok": False, "error": error}
