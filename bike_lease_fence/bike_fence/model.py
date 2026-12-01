"""领域模型：站点主属声明、逻辑事件流与场景包。

所有时间均为整数逻辑时刻（tick），系统不读取任何外部时钟；
事件全局序号 ``seq`` 在生成时按写入顺序分配，同一逻辑时刻按
``(time, seq)`` 稳定排序处理。
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any


class EventType:
    LEASE_APPLY = "LEASE_APPLY"
    LEASE_RENEW = "LEASE_RENEW"
    LEASE_RELEASE = "LEASE_RELEASE"
    LINK_LOST = "LINK_LOST"
    LINK_RECONNECT = "LINK_RECONNECT"
    VEHICLE_WRITE = "VEHICLE_WRITE"
    CONFIG_UPDATE = "CONFIG_UPDATE"


LEASE_EVENT_TYPES = {
    EventType.LEASE_APPLY,
    EventType.LEASE_RENEW,
    EventType.LEASE_RELEASE,
}
LINK_EVENT_TYPES = {EventType.LINK_LOST, EventType.LINK_RECONNECT}
WRITE_EVENT_TYPES = {EventType.VEHICLE_WRITE, EventType.CONFIG_UPDATE}


class LeaseState:
    IDLE = "IDLE"
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    RELEASED = "RELEASED"
    REVOKED = "REVOKED"


class Verdict:
    ALLOW = "ALLOW"
    REJECT = "REJECT"


class RejectReason:
    STALE_TOKEN = "STALE_TOKEN"
    NO_OWNER = "NO_OWNER"


@dataclasses.dataclass(frozen=True)
class Declaration:
    """站点终端主属声明：终端标识、租约时长（逻辑 tick）、优先级。"""

    terminal_id: str
    site_id: str
    lease_ttl: int
    priority: int
    terminal_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Declaration":
        return cls(
            terminal_id=str(data["terminal_id"]),
            site_id=str(data["site_id"]),
            lease_ttl=int(data["lease_ttl"]),
            priority=int(data["priority"]),
            terminal_name=str(data.get("terminal_name", "")),
        )


@dataclasses.dataclass
class Event:
    """事件流中的一条记录。

    ``token`` 为写入/配置请求携带的栅栏令牌；租约类事件为 None。
    ``sent_at`` 为请求在终端侧的发送逻辑时刻，用于在途请求处置分析。
    ``payload`` 承载车辆数（``bike_count``）或配置键值。
    ``tags`` 为生成期打上的场景标签，便于复盘定位关键争议。
    """

    seq: int
    time: int
    site_id: str
    terminal_id: str
    etype: str
    token: int | None = None
    sent_at: int | None = None
    payload: dict[str, Any] = dataclasses.field(default_factory=dict)
    tags: list[str] = dataclasses.field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Event":
        return cls(
            seq=int(data["seq"]),
            time=int(data["time"]),
            site_id=str(data["site_id"]),
            terminal_id=str(data["terminal_id"]),
            etype=str(data["etype"]),
            token=None if data.get("token") is None else int(data["token"]),
            sent_at=None if data.get("sent_at") is None else int(data["sent_at"]),
            payload=dict(data.get("payload") or {}),
            tags=list(data.get("tags") or []),
            note=str(data.get("note", "")),
        )


@dataclasses.dataclass
class ScenarioBundle:
    """一次可复现的样本：种子、声明、事件流与生成元信息。"""

    seed: int
    declarations: list[Declaration]
    events: list[Event]
    meta: dict[str, Any] = dataclasses.field(default_factory=dict)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(
            {
                "seed": self.seed,
                "meta": self.meta,
                "declarations": [d.to_dict() for d in self.declarations],
                "events": [e.to_dict() for e in self.events],
            },
            ensure_ascii=False,
            indent=indent,
        )

    @classmethod
    def from_json(cls, text: str) -> "ScenarioBundle":
        data = json.loads(text)
        return cls(
            seed=int(data["seed"]),
            meta=dict(data.get("meta") or {}),
            declarations=[Declaration.from_dict(d) for d in data["declarations"]],
            events=[Event.from_dict(e) for e in data["events"]],
        )

    def write_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(self.to_json())

    @classmethod
    def read_json(cls, path: str) -> "ScenarioBundle":
        with open(path, "r", encoding="utf-8") as handle:
            return cls.from_json(handle.read())

    def sorted_events(self) -> list[Event]:
        return sorted(self.events, key=lambda e: (e.time, e.seq))

    def declarations_by_terminal(self) -> dict[str, Declaration]:
        return {d.terminal_id: d for d in self.declarations}

    def site_ids(self) -> list[str]:
        seen: list[str] = []
        for declaration in self.declarations:
            if declaration.site_id not in seen:
                seen.append(declaration.site_id)
        return seen
