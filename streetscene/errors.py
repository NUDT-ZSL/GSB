"""Business-level errors and stable process exit codes."""

from __future__ import annotations


EXIT_OK = 0
EXIT_INPUT_MISSING = 2
EXIT_VIEW_PARAMETER_INVALID = 3
EXIT_PARTIAL_PARSE_FAILURE = 4
EXIT_NO_VALID_INPUT = 5
EXIT_OUTPUT_FAILURE = 6
EXIT_INTERNAL = 10


class BusinessError(Exception):
    def __init__(self, code: str, message: str, exit_code: int = EXIT_INTERNAL) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code

    def to_dict(self) -> dict[str, object]:
        return {
            "business_error_code": self.code,
            "message": self.message,
            "exit_code": self.exit_code,
        }


class ParseError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self) -> dict[str, object]:
        return {"error_code": self.code, "message": self.message}

