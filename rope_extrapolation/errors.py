"""Structured errors used by the RoPE extrapolation kernel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RopeError(Exception):
    """An error that can be serialized for the evidence bundle."""

    code: str
    field: str | None = None
    message: str = ""

    def __str__(self) -> str:
        field = f" field={self.field}" if self.field else ""
        detail = f": {self.message}" if self.message else ""
        return f"{self.code}{field}{detail}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": self.code,
            "field": self.field,
            "message": self.message,
        }


class RopeConfigError(RopeError):
    """Invalid RoPE configuration."""

    def __init__(self, field: str | None, message: str) -> None:
        super().__init__(code="E_ROPE_CFG", field=field, message=message)


class RopeBlockError(RopeError):
    """Unblocked and blocked attention disagree beyond tolerance."""

    def __init__(self, field: str | None, message: str) -> None:
        super().__init__(code="E_ROPE_BLOCK", field=field, message=message)


class RopeShortError(RopeError):
    """A candidate extrapolation configuration harms short-context quality."""

    def __init__(self, field: str | None, message: str) -> None:
        super().__init__(code="E_ROPE_SHORT", field=field, message=message)
