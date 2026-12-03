"""Business error types shared by the CLI and evaluator."""


class EvalError(Exception):
    """An expected, user-facing evaluation error."""

    def __init__(self, code: str, message: str, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or []


class ConfigError(EvalError):
    def __init__(self, message: str, details=None):
        super().__init__("E_CONFIG", message, details)


class DataError(EvalError):
    def __init__(self, message: str, details=None):
        super().__init__("E_DATA", message, details)


class MetricError(EvalError):
    def __init__(self, message: str, details=None):
        super().__init__("E_METRIC", message, details)
