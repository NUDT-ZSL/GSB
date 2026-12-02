"""回放领域模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Request:
    """一条制版预览请求（固定种子生成的唯一输入）。

    必备字段：request_id / channel / body / arrival_ms / tenant_id；
    tags 为场景样本标记（越界写、过载洪峰等），供验收与诊断使用。
    """

    request_id: str
    channel: str
    tenant_id: str
    arrival_ms: int
    body: dict[str, Any]
    tags: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "channel": self.channel,
            "tenant_id": self.tenant_id,
            "arrival_ms": self.arrival_ms,
            "body": self.body,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Request":
        return cls(
            request_id=data["request_id"],
            channel=data["channel"],
            tenant_id=data["tenant_id"],
            arrival_ms=int(data["arrival_ms"]),
            body=data["body"],
            tags=tuple(data.get("tags", [])),
        )
