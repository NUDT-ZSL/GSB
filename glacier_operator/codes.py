"""整数业务码定义。

业务码同时作为 CLI 失败时的进程退出码，便于外部调度与验收脚本直接判定。
"""
from __future__ import annotations


class BusinessCode:
    OK = 0
    INPUT_IO_ERROR = 2
    JSON_PARSE_ERROR = 3
    SCHEMA_ERROR = 4
    MISSING_METRIC_CHANNEL = 10
    LENGTH_MISMATCH = 11
    DUPLICATE_CANDIDATE_ID = 12
    INVALID_K = 13
    INVALID_WEIGHTS = 14
    INVALID_CHUNK_SIZE = 15
    INTERNAL_ERROR = 99


CODE_NAMES = {
    BusinessCode.OK: "OK",
    BusinessCode.INPUT_IO_ERROR: "INPUT_IO_ERROR",
    BusinessCode.JSON_PARSE_ERROR: "JSON_PARSE_ERROR",
    BusinessCode.SCHEMA_ERROR: "SCHEMA_ERROR",
    BusinessCode.MISSING_METRIC_CHANNEL: "MISSING_METRIC_CHANNEL",
    BusinessCode.LENGTH_MISMATCH: "LENGTH_MISMATCH",
    BusinessCode.DUPLICATE_CANDIDATE_ID: "DUPLICATE_CANDIDATE_ID",
    BusinessCode.INVALID_K: "INVALID_K",
    BusinessCode.INVALID_WEIGHTS: "INVALID_WEIGHTS",
    BusinessCode.INVALID_CHUNK_SIZE: "INVALID_CHUNK_SIZE",
    BusinessCode.INTERNAL_ERROR: "INTERNAL_ERROR",
}


class CaseValidationError(Exception):
    """输入校验失败；携带整数业务码与结构化细节。"""

    def __init__(self, code: int, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = int(code)
        self.code_name = CODE_NAMES.get(self.code, "UNKNOWN_BUSINESS_CODE")
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "business_code": self.code,
            "code_name": self.code_name,
            "message": self.message,
            "details": self.details,
        }
