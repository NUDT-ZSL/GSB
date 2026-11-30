"""Error types used by the scheduler input layer."""


class ValidationError(ValueError):
    """Raised when declarations or requests violate the input contract."""

    def __init__(self, errors):
        self.errors = list(errors)
        message = "invalid input: " + "; ".join(self.errors)
        super().__init__(message)
