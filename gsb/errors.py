class GSBError(Exception):
    """Base class for a business-level, readable analysis error."""

    code = "E_GSB"

    def __init__(self, message, *, code=None, details=None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = details or {}

    def as_dict(self):
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


class ConfigError(GSBError):
    code = "E_CONFIG"


class TemplateValidationError(GSBError):
    code = "E_TEMPLATE"


class InputError(GSBError):
    code = "E_INPUT"
