from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


EXIT_OK = 0
EXIT_USAGE = 2
EXIT_INPUT = 3
EXIT_SAMPLE_RATE = 4
EXIT_NO_SPEECH = 5
EXIT_WINDOW_INFEASIBLE = 6
EXIT_PROCESSING = 7


@dataclass
class AppError(Exception):
    marker: str
    message: str
    exit_code: int
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.message

    def as_record(self) -> dict[str, Any]:
        return {
            "code": self.exit_code,
            "marker": self.marker,
            "message": self.message,
            "details": self.details,
        }
