"""Typed errors carrying stable JSON error codes and integer exit codes."""
from __future__ import annotations


class LabelInspectError(Exception):
    code = "E_INTERNAL"
    exit_code = 5

    def to_payload(self) -> dict:
        return {"ok": False, "error_code": self.code, "message": str(self)}


class InvalidArgumentError(LabelInspectError):
    code = "E_INVALID_ARGUMENT"
    exit_code = 2


class InputNotFoundError(LabelInspectError):
    code = "E_INPUT_NOT_FOUND"
    exit_code = 3


class InvalidConfigError(LabelInspectError):
    code = "E_INVALID_CONFIG"
    exit_code = 2


class PipelineTimeoutError(LabelInspectError):
    code = "E_TIMEOUT"
    exit_code = 4
