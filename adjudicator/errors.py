"""Business error types and stable business codes."""


class BusinessError(Exception):
    code = "E_BUSINESS"

    def __init__(self, message, field=None):
        self.message = message
        self.field = field
        super().__init__(message)

    def as_dict(self):
        result = {"ok": False, "code": self.code, "message": self.message}
        if self.field is not None:
            result["field"] = self.field
        return result


class ConfigError(BusinessError):
    code = "E_CONFIG"


class NotFoundError(BusinessError):
    code = "E_NOT_FOUND"
