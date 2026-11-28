"""Business exceptions and stable error codes used by the CLI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class MineSurveyError(Exception):
    code: str
    message: str
    path: str = "$"
    exit_code: int = 3
    details: dict[str, Any] | None = None

    def __str__(self) -> str:
        return f"{self.code}: {self.message} (at {self.path})"

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "path": self.path,
            },
        }
        if self.details:
            result["error"]["details"] = self.details
        return result


class ValidationError(MineSurveyError):
    def __init__(
        self,
        code: str,
        message: str,
        path: str = "$",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            path=path,
            exit_code=2,
            details=details,
        )


class ProcessingError(MineSurveyError):
    def __init__(
        self,
        code: str,
        message: str,
        path: str = "$",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            path=path,
            exit_code=3,
            details=details,
        )


# Stable public business error codes.
E_SCHEMA = "E100_SCHEMA"
E_DUPLICATE_ID = "E101_DUPLICATE_ID"
E_CHAINAGE_MONOTONIC = "E102_CHAINAGE_MONOTONIC"
E_CHAINAGE_REFERENCE = "E103_CHAINAGE_REFERENCE"
E_CONFIDENCE_RANGE = "E104_CONFIDENCE_RANGE"
E_SECTION_REFERENCE = "E105_SECTION_REFERENCE"
E_CONNECTION = "E106_CONNECTION"
E_PARAMETER = "E107_PARAMETER"
E_SECTION_GEOMETRY = "E108_SECTION_GEOMETRY"
E_GEOMETRY_PROCESSING = "E200_GEOMETRY_PROCESSING"
E_DETERMINISM = "E300_DETERMINISM"
E_INTERNAL = "E900_INTERNAL"
