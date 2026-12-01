"""Business error types shared by the CLI and pipeline."""

from __future__ import annotations


class BusinessError(Exception):
    """An expected failure that must be shown as a stable business error code."""

    def __init__(self, code: str, exit_code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.message = message

    def render(self) -> str:
        return f"{self.code}: {self.message}"


def config_not_found(path: object) -> BusinessError:
    return BusinessError(
        "E1001",
        101,
        f"configuration file not found or not readable: {path}",
    )


def invalid_config(message: str) -> BusinessError:
    return BusinessError("E1002", 102, message)


def input_file_not_found(field: str, path: object) -> BusinessError:
    return BusinessError(
        "E1003",
        103,
        f"input file declared by '{field}' does not exist: {path}",
    )


def invalid_input(field: str, message: str) -> BusinessError:
    return BusinessError("E1004", 104, f"invalid {field}: {message}")


def non_finite_training(message: str) -> BusinessError:
    return BusinessError("E2001", 201, message)
