"""Business error codes used by the command line interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


EXIT_STATUS: dict[str, int] = {
    "E_INPUT": 2,
    "E_BIND": 3,
    "E_RUN": 4,
}


@dataclass
class FacePipeError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def exit_status(self) -> int:
        return EXIT_STATUS.get(self.code, 4)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": self.code,
            "message": self.message,
            **self.details,
        }

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"
