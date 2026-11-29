"""Business errors exposed by the query rewrite pipeline."""


class QueryError(Exception):
    """An expected, user-visible query error with a stable business code."""

    def __init__(self, code, message, *, detail=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}

    def to_dict(self):
        result = {"code": self.code, "message": self.message}
        if self.detail:
            result["detail"] = self.detail
        return result


class ParseError(QueryError):
    def __init__(self, message, *, detail=None):
        super().__init__("E_PARSE", message, detail=detail)


class UnsupportedSqlError(QueryError):
    def __init__(self, message, *, detail=None):
        super().__init__("E_UNSUPPORTED_SQL", message, detail=detail)


class UnknownTableError(QueryError):
    def __init__(self, table):
        super().__init__("E_UNKNOWN_TABLE", "unknown table: %s" % table, detail={"table": table})


class UnknownColumnError(QueryError):
    def __init__(self, column, *, scope=None):
        super().__init__(
            "E_UNKNOWN_COLUMN",
            "unknown column: %s" % column,
            detail={"column": column, "scope": scope},
        )


class AmbiguousColumnError(QueryError):
    def __init__(self, column, candidates):
        super().__init__(
            "E_AMBIGUOUS_COLUMN",
            "ambiguous column: %s" % column,
            detail={"column": column, "candidates": candidates},
        )

