"""业务错误码 (E_xxx) 与整数退出码的统一定义."""


class DiagError(Exception):
    """所有业务错误的基类, 携带 E_xxx 业务码与整数退出码."""

    code = "E_INTERNAL"
    exit_code = 70

    def __init__(self, message="", detail=None):
        super().__init__(message or self.code)
        self.message = message or self.code
        self.detail = detail

    def to_dict(self):
        out = {"code": self.code, "message": self.message}
        if self.detail is not None:
            out["detail"] = self.detail
        return out


class InvalidSpanError(DiagError):
    code = "E_INVALID_SPAN"
    exit_code = 2


class InvalidEventError(DiagError):
    code = "E_INVALID_EVENT"
    exit_code = 3


class EmptyBatchError(DiagError):
    code = "E_EMPTY_BATCH"
    exit_code = 4


class BadJsonError(DiagError):
    code = "E_BAD_JSON"
    exit_code = 5


class DuplicateSpanError(DiagError):
    code = "E_DUPLICATE_SPAN"
    exit_code = 6


class UnknownTraceError(DiagError):
    code = "E_UNKNOWN_TRACE"
    exit_code = 7


class UnknownVersionError(DiagError):
    code = "E_UNKNOWN_VERSION"
    exit_code = 8


ALL_CODES = {
    cls.code: cls.exit_code
    for cls in (
        InvalidSpanError,
        InvalidEventError,
        EmptyBatchError,
        BadJsonError,
        DuplicateSpanError,
        UnknownTraceError,
        UnknownVersionError,
        DiagError,
    )
}
