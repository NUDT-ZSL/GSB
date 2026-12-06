"""Business errors carrying stable ``E_`` prefixed codes."""

from __future__ import annotations


class SpectralKernelError(Exception):
    """Base class for expected, reportable kernel failures."""

    code = "E_SPECTRAL_KERNEL"
    exit_code = 1

    def __init__(self, message: str, code: str | None = None, *, details: object = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        self.details = details


class InputBundleError(SpectralKernelError):
    code = "E_INPUT_BUNDLE"


class RequestValidationError(SpectralKernelError):
    code = "E_INVALID_REQUEST"
    exit_code = 2


class RequestProcessingError(SpectralKernelError):
    code = "E_REQUEST_FAILED"
    exit_code = 2


class LedgerError(SpectralKernelError):
    code = "E_LEDGER"


class AcceptanceError(SpectralKernelError):
    code = "E_ACCEPTANCE_FAILED"
    exit_code = 3
