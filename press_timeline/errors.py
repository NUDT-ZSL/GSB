"""Typed errors for the workbench."""


class WorkbenchError(Exception):
    """Base class for expected command-line failures."""


class InputFormatError(WorkbenchError):
    """Raised when an input file cannot be read or validated."""


class SchemaCompatibilityError(WorkbenchError):
    """Raised when a persisted graph has an unknown or obsolete structure."""


class GoldFormatError(WorkbenchError):
    """Raised when the human gold sample has an invalid schema."""
