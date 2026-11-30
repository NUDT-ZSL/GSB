from __future__ import annotations

from typing import Any


class ServiceError(Exception):
    """An error that can be returned through the HTTP API without leaking a traceback."""

    code = "service_error"
    status_code = 400

    def __init__(self, message: str, *, details: Any | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.details is not None:
            payload["details"] = self.details
        return payload


class ConfigurationError(ServiceError):
    code = "invalid_configuration"
    status_code = 400


class AssetError(ServiceError):
    code = "invalid_assets"
    status_code = 400


class ShardValidationError(AssetError):
    code = "invalid_gradient_shards"


class NotFoundError(ServiceError):
    code = "not_found"
    status_code = 404
