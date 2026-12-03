from __future__ import annotations


class BusinessError(Exception):
    """An expected business/configuration error with an E_ prefixed code."""

    def __init__(self, code: str, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


def fail(code: str, message: str, exit_code: int = 2) -> None:
    raise BusinessError(code, message, exit_code)
