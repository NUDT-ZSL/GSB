from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class KernelError(Exception):
    code: str
    message: str
    node_path: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        prefix = f"{self.code}"
        if self.node_path:
            prefix += f" at {self.node_path}"
        return f"{prefix}: {self.message}"

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.node_path is not None:
            payload["node_path"] = self.node_path
        if self.details:
            payload["details"] = self.details
        return payload


class PlanStructureError(KernelError):
    def __init__(
        self,
        message: str,
        node_path: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="E_PLAN_STRUCT",
            message=message,
            node_path=node_path,
            details=details or {},
        )


class StateConflictError(KernelError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="E_STATE_CONFLICT",
            message=message,
            details=details or {},
        )
