"""Business-level errors used by the adjudication kernel."""


class ParseError(ValueError):
    """Raised when a query cannot be parsed or references unknown objects."""

    code = "E_PARSE"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class GenerationError(RuntimeError):
    """Raised when deterministic sample generation cannot complete."""
