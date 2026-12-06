class KernelError(Exception):
    """Base class for expected kernel input or adjudication errors."""


class InputValidationError(KernelError):
    """Raised when generated/input data violates the kernel schema."""
