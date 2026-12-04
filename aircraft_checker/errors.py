"""Business error types used by the checker."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional


CODE_PRIORITY = {"E_REF": 0, "E_POSE": 1, "E_INPUT": 2}


class BusinessError(Exception):
    """A refused-load error with a stable business error code."""

    def __init__(
        self,
        code: str,
        message: str,
        issues: Optional[Iterable[Dict[str, Any]]] = None,
    ) -> None:
        self.code = code
        self.message = message
        self.issues: List[Dict[str, Any]] = list(issues or [])
        super().__init__(f"{code}: {message}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "issues": self.issues,
        }


def issue(
    code: str,
    path: str,
    message: str,
    **details: Any,
) -> Dict[str, Any]:
    item: Dict[str, Any] = {"code": code, "path": path, "message": message}
    item.update(details)
    return item


def raise_if_issues(issues: List[Dict[str, Any]], source: str) -> None:
    if not issues:
        return
    ordered = sorted(
        issues,
        key=lambda item: CODE_PRIORITY.get(item.get("code", ""), 99),
    )
    primary = ordered[0]
    raise BusinessError(
        str(primary.get("code", "E_INPUT")),
        f"拒绝装载 {source}: {primary.get('message', '输入数据无效')}",
        ordered,
    )
