"""业务错误与稳定业务码。"""

from __future__ import annotations

from typing import Any


class CanopyReconcileError(Exception):
    """所有可预期裁决错误的基类。"""

    business_code = "E_CANOPY_INTERNAL"
    exit_code = 1

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        business_code: str | None = None,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}
        if business_code is not None:
            self.business_code = business_code
        if exit_code is not None:
            self.exit_code = exit_code

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "business_code": self.business_code,
            "exit_code": self.exit_code,
            "message": self.message,
            "details": self.details,
        }


class InputFileError(CanopyReconcileError):
    business_code = "E_INPUT_FILE_NOT_FOUND"
    exit_code = 2


class JsonParseError(CanopyReconcileError):
    business_code = "E_JSON_PARSE"
    exit_code = 2


class BaselineFormatError(CanopyReconcileError):
    business_code = "E_BASELINE_FORMAT"
    exit_code = 2


class LogFormatError(CanopyReconcileError):
    business_code = "E_LOG_FORMAT"
    exit_code = 2


class MissingSiteIdError(CanopyReconcileError):
    business_code = "E_SITE_ID_MISSING"
    exit_code = 2


class DuplicateContentConflictError(CanopyReconcileError):
    business_code = "E_DUPLICATE_CONTENT_CONFLICT"
    exit_code = 2


class OutputWriteError(CanopyReconcileError):
    business_code = "E_OUTPUT_WRITE"
    exit_code = 3
