"""Typed validation and scheduling errors."""

from __future__ import annotations


class SchedulerInputError(ValueError):
    """Raised when an input bundle or database state is structurally invalid."""


class CheckpointError(RuntimeError):
    """Raised when a committed SQLite checkpoint cannot be restored."""
