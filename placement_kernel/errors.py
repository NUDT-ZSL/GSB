from __future__ import annotations


class PlacementKernelError(Exception):
    """Base class for kernel failures."""


class InputValidationError(PlacementKernelError):
    """Raised when node, declaration, or Pod input does not satisfy the contract."""


class VerificationError(PlacementKernelError):
    """Raised when an internal invariant or read-back check fails."""

