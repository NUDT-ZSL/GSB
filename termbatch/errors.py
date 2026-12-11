class BatchInputError(Exception):
    """A readable, line-addressable input error."""

    def __init__(self, message, *, line=None, field=None, request_seq=None):
        self.message = message
        self.line = line
        self.field = field
        self.request_seq = request_seq
        parts = []
        if line is not None:
            parts.append(f"line {line}")
        if request_seq is not None:
            parts.append(f"request_seq={request_seq}")
        if field:
            parts.append(f"field={field}")
        prefix = " (" + ", ".join(parts) + ")" if parts else ""
        super().__init__(message + prefix)


class ParameterError(BatchInputError):
    pass


class ReferenceError(BatchInputError):
    pass

