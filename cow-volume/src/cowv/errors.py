"""稳定的 E_xxx 业务错误码。

任何异常输入都抛出 :class:`CowError`，其中 ``code`` 为稳定业务码，
``context`` 为可定位上下文（快照编号、块号、请求编号等）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


CODES = {
    "E_DUPLICATE_SNAPSHOT": "快照编号重复",
    "E_PARENT_MISSING": "父快照缺失",
    "E_PARENT_CYCLE": "父链成环",
    "E_NO_ROOT": "缺少根快照（parent 为 null 的快照）",
    "E_MULTI_ROOT": "存在多个根快照",
    "E_VIEW_NOT_FOUND": "读取请求引用了不存在的快照视图",
    "E_SNAPSHOT_NOT_FOUND": "删除指令引用了不存在的快照编号",
    "E_SNAPSHOT_DELETED": "目标快照已被删除",
    "E_DELETE_BLOCKED_CHILD": "存在未删除子快照，删除被阻断",
    "E_DELETE_BLOCKED_READER": "存在以该快照视图登记的活动读者，删除被阻断",
    "E_BLOCK_RECLAIMED": "读取命中已回收块，读值不再可解析",
    "E_VOLUME_CHANGED": "卷映像摘要与已持久化状态不一致，拒绝在变更后的源文件上续跑",
    "E_BAD_READER_ACTION": "读者事件动作非法（仅支持 register/release）",
}


@dataclass
class CowError(Exception):
    """带稳定业务码与定位上下文的异常。"""

    code: str
    context: dict[str, Any] = field(default_factory=dict)
    message: str = ""

    def __str__(self) -> str:
        base = f"{self.code}: {self.message or CODES.get(self.code, '')}"
        return f"{base} | context={self.context}"

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message or CODES.get(self.code, ""),
                "context": self.context}
