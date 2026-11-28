from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class BusinessError(Exception):
    code: str
    message: str
    frame: int | None = None
    path: str = ""
    detail: dict[str, Any] | None = None

    def __str__(self) -> str:
        location = self.path or "<root>"
        frame = "?" if self.frame is None else str(self.frame)
        return f"{self.code} frame={frame} path={location}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "frame": self.frame,
            "path": self.path,
            "message": self.message,
        }
        if self.detail:
            payload["detail"] = self.detail
        return payload

