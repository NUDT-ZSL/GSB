"""Business errors used by the command line entry point."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    details: dict[str, Any] | None = None
    exit_code: int = 2

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return {"error": payload}


E_MISSING_IMAGES = "UI-E001"
E_CLASS_DICTIONARY = "UI-E002"
E_IMAGE_SIZE = "UI-E003"
E_CONFIG = "UI-E004"
E_IMAGE_READ = "UI-E005"
E_OUTPUT = "UI-E006"

