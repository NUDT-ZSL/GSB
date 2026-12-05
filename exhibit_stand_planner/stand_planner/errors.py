"""Exception types for the exhibit stand planner."""

from __future__ import annotations


class PlannerError(Exception):
    """Base class for all planner errors."""


class InputFileError(PlannerError):
    """An input file cannot be read or parsed."""


class SchemaValidationError(PlannerError):
    """One or more input documents violate the declared schema."""

    def __init__(self, errors: list[dict]):
        self.errors = errors
        count = len(errors)
        super().__init__(f"E_SCHEMA: {count} input validation error(s)")
