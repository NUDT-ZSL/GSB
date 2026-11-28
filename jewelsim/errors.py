"""Stable, machine-readable domain errors."""


class JewelError(Exception):
    """An error that can be serialized by the CLI and HTTP layer."""

    def __init__(self, code, message, status=400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}

    def to_dict(self):
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


def bad_request(code, message, details=None):
    return JewelError(code, message, status=400, details=details)


def not_found(code, message, details=None):
    return JewelError(code, message, status=404, details=details)


def conflict(code, message, details=None):
    return JewelError(code, message, status=409, details=details)


def unprocessable(code, message, details=None):
    return JewelError(code, message, status=422, details=details)
