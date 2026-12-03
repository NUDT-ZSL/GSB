"""Business errors with stable, user-visible codes."""

from __future__ import annotations


ERROR_CODES = {
    "E_SAMPLE_RATE_MISMATCH": 11,
    "E_FRAME_LONGER_THAN_CLIP": 12,
    "E_TEMPLATE_MISSING": 13,
    "E_TRUTH_SAMPLES_MISMATCH": 14,
    "E_INVALID_CONFIG": 15,
    "E_AUDIO_READ": 16,
    "E_TRUTH_READ": 17,
    "E_TEMPLATE_INVALID": 18,
}


class BusinessError(Exception):
    """An expected validation failure that must stop before any output commit."""

    def __init__(self, code: str, message: str, detail: dict | None = None):
        if code not in ERROR_CODES:
            raise ValueError(f"unknown business error code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}

    def as_dict(self) -> dict:
        return {
            "ok": False,
            "error_code": self.code,
            "exit_code": ERROR_CODES[self.code],
            "message": self.message,
            "detail": self.detail,
        }
