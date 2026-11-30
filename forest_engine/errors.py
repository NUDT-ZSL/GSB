"""Business errors shared by the command line and library entry points."""


class EngineError(Exception):
    code = "E_ENGINE"
    http_status = 400

    def __init__(self, message, *, path=None, details=None):
        self.message = message
        self.path = path
        self.details = details or {}
        location = f" at {path}" if path else ""
        super().__init__(f"{message}{location}")

    def to_dict(self):
        result = {"code": self.code, "message": str(self)}
        if self.path:
            result["path"] = self.path
        if self.details:
            result["details"] = self.details
        return result


class PlanError(EngineError):
    code = "E_PLAN"


class DataError(EngineError):
    code = "E_DATA"


class ExecutionError(EngineError):
    code = "E_EXEC"
