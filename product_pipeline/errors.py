"""Business errors shared by the CLI and HTTP API."""

from __future__ import annotations


class PipelineError(RuntimeError):
    def __init__(self, code: str, message: str, http_status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def from_value_error(error: ValueError) -> PipelineError:
    text = str(error)
    if ": " in text:
        code, message = text.split(": ", 1)
    else:
        code, message = "INVALID_PARAMETER", text
    status = 422 if code == "RANGE_OUT_OF_BOUNDS" else 400
    return PipelineError(code, message, status)
