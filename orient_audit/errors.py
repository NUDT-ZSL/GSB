"""Structured kernel errors with stable error codes."""


class AuditError(Exception):
    """Base class for all kernel errors.

    ``code`` is one of the stable codes required by the task:
    ``E_SCHEMA`` for load/validation failures and ``E_PARA`` for query
    parameter out-of-range failures.
    """

    code = "E_AUDIT"

    def __init__(self, message, object_id=None, field=None):
        super().__init__(message)
        self.message = message
        self.object_id = object_id
        self.field = field

    def to_dict(self):
        return {
            "code": self.code,
            "message": self.message,
            "object_id": self.object_id,
            "field": self.field,
        }

    def __str__(self):
        loc = []
        if self.object_id is not None:
            loc.append(f"object={self.object_id}")
        if self.field is not None:
            loc.append(f"field={self.field}")
        suffix = (" (" + ", ".join(loc) + ")") if loc else ""
        return f"[{self.code}] {self.message}{suffix}"


class SchemaError(AuditError):
    """Input schema / constraint violation while loading."""

    code = "E_SCHEMA"


class ParaError(AuditError):
    """Query / function parameter out of the declared domain."""

    code = "E_PARA"
