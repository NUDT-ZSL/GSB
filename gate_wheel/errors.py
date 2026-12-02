from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    field: str | None = None
    event_id: str | None = None
    value: Any = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.field is not None:
            result["field"] = self.field
        if self.event_id is not None:
            result["event_id"] = self.event_id
        if self.value is not None:
            result["value"] = self.value
        return result


class GateWheelError(Exception):
    def __init__(self, diagnostics: Diagnostic | list[Diagnostic]):
        if isinstance(diagnostics, Diagnostic):
            diagnostics = [diagnostics]
        self.diagnostics = diagnostics
        self.code = diagnostics[0].code if diagnostics else "E_EVENT"
        super().__init__("; ".join(item.message for item in diagnostics))

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": self.code,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
        }

    @classmethod
    def from_message(
        cls,
        code: str,
        message: str,
        *,
        field: str | None = None,
        event_id: str | None = None,
        value: Any = None,
    ) -> "GateWheelError":
        return cls(
            Diagnostic(
                code=code,
                message=message,
                field=field,
                event_id=event_id,
                value=value,
            )
        )


def config_error(message: str, field: str | None = None, value: Any = None) -> GateWheelError:
    return GateWheelError(
        Diagnostic(code="E_CONFIG", message=message, field=field, value=value)
    )


def event_error(
    message: str,
    event_id: str | None = None,
    field: str | None = None,
    value: Any = None,
) -> GateWheelError:
    return GateWheelError(
        Diagnostic(
            code="E_EVENT",
            message=message,
            field=field,
            event_id=event_id,
            value=value,
        )
    )

