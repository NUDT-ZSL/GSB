from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "message": self.message, "details": self.details}


E_PARA = "E_PARA"
E_CONFIG = "E_CONFIG"
E_INDEX = "E_INDEX"
E_DB = "E_DB"
