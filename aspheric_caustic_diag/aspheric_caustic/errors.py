"""Business error types used by the CLI and persistence layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": "error",
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


E_INPUT_MISSING = "E_INPUT_MISSING"
E_SCHEMA_INCOMPATIBLE = "E_SCHEMA_INCOMPATIBLE"
E_SCENE_HASH_MISMATCH = "E_SCENE_HASH_MISMATCH"
E_VIEW_NOT_FOUND = "E_VIEW_NOT_FOUND"
E_LIGHT_NOT_FOUND = "E_LIGHT_NOT_FOUND"
E_SNAPSHOT_CORRUPT = "E_SNAPSHOT_CORRUPT"
E_INVALID_ARGUMENT = "E_INVALID_ARGUMENT"
