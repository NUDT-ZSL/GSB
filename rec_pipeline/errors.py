"""业务错误码。

所有可预期的异常都带稳定的业务错误码, 同时写入 stderr 与结果 JSON。
单条坏记录不抛异常, 仅累计到错误统计; 整体性致命错误抛 :class:`PipelineError`。
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any


class ErrorCode:
    E_EMPTY_LOG = "E_EMPTY_LOG"
    E_MISSING_COLUMN = "E_MISSING_COLUMN"
    E_BAD_TIMESTAMP = "E_BAD_TIMESTAMP"
    E_FUTURE_TIMESTAMP = "E_FUTURE_TIMESTAMP"
    E_DUPLICATE_KEY = "E_DUPLICATE_KEY"
    E_MISSING_FEATURE = "E_MISSING_FEATURE"
    E_BAD_RECORD = "E_BAD_RECORD"
    E_CVR_TOO_FEW = "E_CVR_TOO_FEW"
    E_SPLIT_TOO_SMALL = "E_SPLIT_TOO_SMALL"
    E_DB = "E_DB"
    E_CONFIG = "E_CONFIG"


FATAL_CODES = frozenset(
    {
        ErrorCode.E_EMPTY_LOG,
        ErrorCode.E_MISSING_COLUMN,
        ErrorCode.E_CONFIG,
        ErrorCode.E_SPLIT_TOO_SMALL,
        ErrorCode.E_DB,
    }
)


@dataclass
class PipelineError(Exception):
    """整体性致命错误, 携带业务错误码与上下文。"""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


@dataclass
class ErrorCollector:
    """累计单条坏记录错误, 并镜像输出到 stderr。"""

    records: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    echo_stderr: bool = True

    def add(
        self,
        code: str,
        message: str,
        *,
        request_id: str | None = None,
        raw: Any = None,
    ) -> None:
        entry = {
            "code": code,
            "message": message,
            "request_id": request_id,
            "raw": raw,
        }
        self.records.append(entry)
        self.counts[code] = self.counts.get(code, 0) + 1
        if self.echo_stderr:
            print(
                f"[WARN] {code} request_id={request_id} {message}",
                file=sys.stderr,
            )

    def summary(self) -> dict[str, Any]:
        return {"total": len(self.records), "counts": dict(self.counts)}


def emit_fatal(err: PipelineError) -> None:
    """致命错误同时写 stderr 与结果 JSON (由 CLI 负责落盘)。"""

    payload = {
        "status": "error",
        "error": {
            "code": err.code,
            "message": err.message,
            "details": err.details,
        },
    }
    print(f"[FATAL] {err}", file=sys.stderr)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
