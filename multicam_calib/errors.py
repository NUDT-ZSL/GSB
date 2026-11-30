"""Structured errors used by the command line interface."""


class CalibrationError(RuntimeError):
    """An error with a stable machine-readable identifier."""

    def __init__(self, code, message, details=None, exit_code=3):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.exit_code = exit_code

