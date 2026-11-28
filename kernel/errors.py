"""业务错误码定义。

所有内核可预期的失败都抛出 :class:`KernelError`，携带稳定的字符串错误码、
HTTP 风格的数字状态以及面向观察面的可读消息。错误码在 README 中登记，
CLI 入口据此以非零状态退出，绝不静默返回空结果。
"""

from __future__ import annotations


ERR_EMPTY_RECORDS = "E1001_EMPTY_RECORDS"
ERR_INVALID_PARAM = "E2001_INVALID_QUERY_PARAM"
ERR_UNKNOWN_COLUMN = "E2002_UNKNOWN_COLUMN"
ERR_UNSUPPORTED_OP = "E2003_UNSUPPORTED_OPERATOR"
ERR_ALL_BLOCKS_EXCLUDED = "W3001_ALL_BLOCKS_EXCLUDED"
ERR_STORE_NOT_FOUND = "E4001_STORE_NOT_FOUND"
ERR_STORE_FINGERPRINT_MISMATCH = "E4002_STORE_FINGERPRINT_MISMATCH"
ERR_MANIFEST_CORRUPT = "E4003_MANIFEST_CORRUPT"
ERR_INDEX_CORRUPT = "E4004_INDEX_CORRUPT"


ERROR_MESSAGES = {
    ERR_EMPTY_RECORDS: "交易流水为空，无法构建列块",
    ERR_INVALID_PARAM: "查询参数越界或类型不合法",
    ERR_UNKNOWN_COLUMN: "谓词引用了模式中不存在的列",
    ERR_UNSUPPORTED_OP: "谓词使用了内核不支持的运算符",
    ERR_ALL_BLOCKS_EXCLUDED: "所有列块均被跳过索引排除，结果集为空",
    ERR_STORE_NOT_FOUND: "持久化目录不存在或清单文件缺失",
    ERR_STORE_FINGERPRINT_MISMATCH: "持久化指纹与当前配置/数据不一致，禁止复用",
    ERR_MANIFEST_CORRUPT: "清单文件损坏或校验和不匹配",
    ERR_INDEX_CORRUPT: "跳过索引条目损坏或与列块内容不符",
}


class KernelError(Exception):
    """带稳定错误码的内核异常。"""

    def __init__(self, code: str, detail: str | None = None):
        self.code = code
        self.detail = detail or ERROR_MESSAGES.get(code, code)
        super().__init__(f"{code}: {self.detail}")

    def to_dict(self) -> dict:
        return {"code": self.code, "message": ERROR_MESSAGES.get(self.code, self.code), "detail": self.detail}


class AllBlocksExcluded(KernelError):
    """全部块被排除属于可观察的告警，而不是崩溃。"""

    def __init__(self, exclusions: list[dict]):
        super().__init__(ERR_ALL_BLOCKS_EXCLUDED)
        self.exclusions = exclusions
