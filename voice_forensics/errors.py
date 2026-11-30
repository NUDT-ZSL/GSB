from __future__ import annotations

from typing import Any


class AppError(Exception):
    """An expected, machine-readable application error."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


ERROR_STATUS = {
    "INVALID_REQUEST": 422,
    "MISSING_CHANNEL_METADATA": 422,
    "INVALID_TARGET_FAR": 422,
    "INVALID_CALIBRATION": 422,
    "AUDIO_REQUIRED": 422,
    "INVALID_AUDIO": 422,
    "INSUFFICIENT_VOICE": 422,
    "NO_REGISTRATION": 409,
    "NO_VALID_PROBE": 422,
    "NO_VALID_REGISTRATION": 422,
    "TASK_NOT_FOUND": 404,
    "VERSION_NOT_FOUND": 404,
    "STORAGE_ERROR": 500,
}
