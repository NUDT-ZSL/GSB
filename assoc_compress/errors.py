"""错误码与诊断结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

E_REF = "E_REF"
E_OFFSET = "E_OFFSET"
E_LAYOUT = "E_LAYOUT"
E_REFERENCE = "E_REFERENCE"
E_INPUT = "E_INPUT"


@dataclass
class Diagnostic:
    """一条结构化诊断；``details`` 中携带可定位的引用编号/行号等信息。"""

    code: str
    severity: str  # "error" | "warning" | "info"
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "details": self.details,
        }


def error_diagnostic(code: str, message: str, **details: Any) -> Diagnostic:
    return Diagnostic(code=code, severity="error", message=message, details=details)

