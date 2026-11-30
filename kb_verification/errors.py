"""Stable business errors used by the verifier."""

from __future__ import annotations


BUSINESS_ERROR_MESSAGES = {
    "E_NO_QUERY": "查询为空或仅包含空白字符",
    "E_MISSING_CITATION": "答案草稿中没有任何显式引用标记",
    "E_UNKNOWN_FRAGMENT": "引用标记指向不存在的片段",
    "E_EMPTY_ANSWER": "答案草稿为空或仅包含空白字符",
    "E_MISSING_DRAFT": "查询没有对应的答案草稿",
    "E_INVALID_JSON": "输入文件不是合法 JSON",
    "E_INPUT": "无法读取输入文件",
    "E_INVALID_INDEX": "片段索引结构无效",
    "E_INVALID_QUERY": "查询记录结构无效",
    "E_INVALID_DRAFT": "答案草稿结构无效",
    "E_NO_QUERIES": "查询清单为空",
    "E_OUTPUT": "无法写入报告文件",
}


class BusinessError(Exception):
    """An expected, stable error that can be serialized in the report."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        query_id: str | None = None,
        details: dict | None = None,
    ) -> None:
        self.code = code
        self.message = message or BUSINESS_ERROR_MESSAGES.get(code, code)
        self.query_id = query_id
        self.details = details or {}
        super().__init__(self.message)

    def to_dict(self) -> dict:
        payload = {"code": self.code, "message": self.message}
        if self.query_id is not None:
            payload["query_id"] = self.query_id
        if self.details:
            payload["details"] = self.details
        return payload


def error_result(
    code: str,
    query_id: str | None,
    query_text: str,
    message: str | None = None,
    **details,
) -> dict:
    error = BusinessError(code, message, query_id=query_id, details=details or None)
    return {
        "query_id": query_id,
        "query": query_text,
        "status": "error",
        "error": error.to_dict(),
        "errors": [error.to_dict()],
    }

