"""Business and internal error helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError:
    code: str
    page_no: int | None
    field: str | None
    offset: int | None
    message: str
    schema_version: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "page_no": self.page_no,
            "field": self.field,
            "offset": self.offset,
            "message": self.message,
        }
        if self.schema_version is not None:
            result["schema_version"] = self.schema_version
        if self.details:
            result["details"] = self.details
        return result


class DefinitionError(ValueError):
    """Raised when a page definition cannot be normalized."""

    def __init__(self, error: BusinessError):
        super().__init__(error.message)
        self.error = error


class WorkbenchError(RuntimeError):
    """A non-definition workbench failure."""

