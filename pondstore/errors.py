"""Stable business errors returned by the storage service."""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """A failure that is safe to expose as a stable business error."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.extra = extra or {}

    def as_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        body.update(self.extra)
        return body


ERROR_STATUS = {
    "E_SESSION_CONFLICT": 409,
    "E_SESSION_NOT_FOUND": 404,
    "E_SEGMENT_DIGEST": 422,
    "E_SEGMENT_CONFLICT": 409,
    "E_SESSION_CLOSED": 410,
    "E_MERGE_DIGEST": 422,
    "E_INVALID_PART": 400,
    "E_INVALID_PART_COUNT": 400,
    "E_INCOMPLETE": 409,
    "E_ALREADY_COMPLETED": 409,
    "E_INVALID_REQUEST": 400,
    "E_INVALID_CATEGORY": 400,
    "E_OBJECT_NOT_FOUND": 404,
    "E_NOT_FOUND": 404,
    "E_INTERNAL": 500,
}


def business_error(code: str, message: str, **extra: Any) -> ApiError:
    return ApiError(
        code,
        message,
        http_status=ERROR_STATUS.get(code, 400),
        extra=extra,
    )

