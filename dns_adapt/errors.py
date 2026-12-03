"""Business error codes for the offline DNS domain-adaptation pipeline."""

ERR_USAGE = 10
ERR_CONFIG = 11
ERR_DATA = 20
ERR_FINGERPRINT_MISMATCH = 30
ERR_CHECKPOINT_NOT_FOUND = 31
ERR_RUNTIME = 40


class PipelineError(Exception):
    """Exception carrying a stable business error code."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code

