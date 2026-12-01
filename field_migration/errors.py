"""Error types and stable business error codes."""

from __future__ import annotations

from typing import Any, Iterable


ERROR_CODES: dict[str, str] = {
    "FM-1001": "DUPLICATE_CHUNK_ID",
    "FM-1002": "INVALID_CHUNK_SIZE",
    "FM-1003": "INVALID_CHECKSUM",
    "FM-1004": "ORPHAN_TERMINAL",
    "FM-1005": "INVALID_NODE_CAPACITY",
    "FM-1006": "DUPLICATE_NODE_ID",
    "FM-1007": "UNKNOWN_SOURCE_NODE",
    "FM-1008": "INVALID_BANDWIDTH",
    "FM-1009": "INVALID_INPUT",
    "FM-1010": "DUPLICATE_TERMINAL_ID",
    "FM-1011": "INVALID_EVENT",
    "FM-1012": "DUPLICATE_NODE_ASSIGNMENT",
    "FM-1013": "UNKNOWN_TERMINAL_REFERENCE",
    "FM-2001": "STATE_INCOMPATIBLE",
    "FM-2002": "PLAN_INCOMPATIBLE",
}


def issue(
    code: str,
    field: str,
    message: str,
    *,
    chunk_id: str | None = None,
    node_id: str | None = None,
    terminal_id: str | None = None,
) -> dict[str, Any]:
    """Create a machine-readable validation issue."""

    result: dict[str, Any] = {
        "code": code,
        "business_code": ERROR_CODES[code],
        "field": field,
        "message": message,
    }
    if chunk_id is not None:
        result["chunk_id"] = chunk_id
    if node_id is not None:
        result["node_id"] = node_id
    if terminal_id is not None:
        result["terminal_id"] = terminal_id
    return result


class MigrationError(Exception):
    """Base error carrying a business code and structured details."""

    exit_code = 3

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Any = None,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.business_code = ERROR_CODES.get(code, "MIGRATION_ERROR")
        self.message = message
        self.details = details
        if exit_code is not None:
            self.exit_code = exit_code

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "ok": False,
            "error": {
                "code": self.code,
                "business_code": self.business_code,
                "message": self.message,
            },
        }
        if self.details is not None:
            body["error"]["details"] = self.details
        return body


class ValidationError(MigrationError):
    """One or more input validation failures; no plan may be produced."""

    exit_code = 2

    def __init__(self, issues: Iterable[dict[str, Any]]) -> None:
        issue_list = list(issues)
        super().__init__(
            "FM-1009",
            f"输入校验失败，共 {len(issue_list)} 项；整份输入已拒绝",
            details=issue_list,
            exit_code=2,
        )
        self.issues = issue_list

    def to_dict(self) -> dict[str, Any]:
        body = super().to_dict()
        body["ok"] = False
        body["rejected"] = True
        body["error"]["issues"] = self.issues
        if self.issues:
            body["error"]["code"] = self.issues[0]["code"]
            body["error"]["business_code"] = self.issues[0]["business_code"]
        return body

