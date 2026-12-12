from __future__ import annotations


class KernelError(RuntimeError):
    """Base class for deterministic kernel failures."""


class InputContractError(KernelError):
    """Raised when a required input contract field or file is invalid."""
