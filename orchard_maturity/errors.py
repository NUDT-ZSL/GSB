"""业务错误码与进程退出码映射。

每个 :class:`BusinessError` 同时携带：
* ``code``：JSON 中的字符串业务错误码，便于程序与技术员检索；
* ``biz_code``：JSON 中的数字业务错误码；
* ``exit_code``：进程整数退出码，不同错误类别互不相同；
* ``details``：触发异常的分块编号或配置键等定位信息。
"""

from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    """可预期的业务输入/状态异常。"""

    code = "BUSINESS_ERROR"
    biz_code = 1900
    exit_code = 1

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        biz_code: int | None = None,
        exit_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if biz_code is not None:
            self.biz_code = biz_code
        if exit_code is not None:
            self.exit_code = exit_code
        self.details = details or {}

    def to_payload(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "business_code": self.biz_code,
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


class InvalidConfigError(BusinessError):
    code = "INVALID_CONFIG"
    biz_code = 1001
    exit_code = 2


class InvalidConvergenceThresholdError(BusinessError):
    code = "INVALID_CONVERGENCE_THRESHOLD"
    biz_code = 1002
    exit_code = 3


class EmptyFeatureColumnError(BusinessError):
    code = "EMPTY_FEATURE_COLUMN"
    biz_code = 1003
    exit_code = 4


class AllRowsIllegalError(BusinessError):
    code = "ALL_ROWS_ILLEGAL"
    biz_code = 1004
    exit_code = 5


class EmptyAdjacencyGraphError(BusinessError):
    code = "EMPTY_ADJACENCY_GRAPH"
    biz_code = 1005
    exit_code = 6


class SeedLabelError(BusinessError):
    code = "INVALID_SEED_LABELS"
    biz_code = 1006
    exit_code = 7


class ResultIOError(BusinessError):
    code = "RESULT_IO_ERROR"
    biz_code = 1007
    exit_code = 8


class QueryTargetNotFoundError(BusinessError):
    code = "QUERY_TARGET_NOT_FOUND"
    biz_code = 1008
    exit_code = 9


class AcceptanceFailedError(BusinessError):
    code = "ACCEPTANCE_FAILED"
    biz_code = 1009
    exit_code = 20


class UnknownPipelineError(BusinessError):
    code = "INTERNAL_PIPELINE_ERROR"
    biz_code = 1999
    exit_code = 1
