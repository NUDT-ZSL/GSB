class ExpansionError(Exception):
    """Base error for expansion failures."""


class InputError(ExpansionError):
    """The layout, snapshot, or write input is invalid."""


class VersionConflictError(ExpansionError):
    """A persisted run belongs to a different or newer layout version."""

