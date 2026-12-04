"""业务错误码定义。

E_INDEX 为任务要求的索引损坏业务码：跳跃表与压缩块边界（块序号 / 偏移 /
最大文档号）不一致时抛出。压缩字节本身损坏走 E_DECODE，目录格式问题走
E_CATALOG，查询参数问题走 E_QUERY。
"""

from __future__ import annotations

from typing import Any


class ArchiveIndexError(Exception):
    """所有内核异常的基类，携带稳定业务码。"""

    code: str = "E_ARCHIVE"

    def __init__(
        self,
        message: str,
        *,
        term: str | None = None,
        block_index: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"[{self.code}] {message}")
        self.message = message
        self.term = term
        self.block_index = block_index
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "term": self.term,
            "block_index": self.block_index,
            "details": self.details,
        }


class CatalogFormatError(ArchiveIndexError):
    """档案目录文件无法解析或字段非法。"""

    code = "E_CATALOG"


class IndexCorruptionError(ArchiveIndexError):
    """跳跃表与压缩层不一致 / 索引结构损坏（业务码 E_INDEX）。"""

    code = "E_INDEX"


class BlockDecodeError(ArchiveIndexError):
    """压缩块帧读取、CRC 或差值解码失败（业务码 E_DECODE）。"""

    code = "E_DECODE"


class QueryError(ArchiveIndexError):
    """查询参数非法（如年份区间倒挂、未知密级）。"""

    code = "E_QUERY"
