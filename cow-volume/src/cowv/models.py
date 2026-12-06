"""卷映像与输入指令的纯数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Overwrite:
    """一次块覆盖写记录。

    ``lba`` 是卷内逻辑块号；``owner`` 是执行覆盖写的快照编号，
    二者共同唯一标识一个物理块。``size`` 为该物理块实际字节数。
    """

    lba: int
    owner: str
    value: str
    size: int

    @property
    def block_id(self) -> str:
        return f"{self.owner}#{self.lba}"

    @classmethod
    def from_dict(cls, raw: dict, owner: str) -> "Overwrite":
        return cls(
            lba=int(raw["lba"]),
            owner=owner,
            value=str(raw["value"]),
            size=int(raw.get("size", 4096)),
        )


@dataclass
class Snapshot:
    """单份快照声明：父标识、逻辑时刻与覆盖写记录。"""

    sid: str
    parent: Optional[str]
    logical_time: int
    overwrites: list[Overwrite] = field(default_factory=list)

    @property
    def is_root(self) -> bool:
        return self.parent is None

    def own_block(self, lba: int) -> Optional[Overwrite]:
        for ov in self.overwrites:
            if ov.lba == lba:
                return ov
        return None

    @classmethod
    def from_dict(cls, raw: dict) -> "Snapshot":
        sid = str(raw["sid"])
        parent = raw.get("parent")
        return cls(
            sid=sid,
            parent=None if parent is None else str(parent),
            logical_time=int(raw["logical_time"]),
            overwrites=[Overwrite.from_dict(o, sid) for o in raw.get("overwrites", [])],
        )


@dataclass
class Volume:
    """一份只读卷映像：默认块大小 + 快照集合。"""

    volume_id: str
    default_block_size: int
    snapshots: dict[str, Snapshot]
    source_path: Optional[str] = None
    source_digest: Optional[str] = None

    @classmethod
    def from_dict(cls, raw: dict, source_path: Optional[str] = None,
                  source_digest: Optional[str] = None) -> "Volume":
        snaps = {s["sid"]: Snapshot.from_dict(s) for s in raw["snapshots"]}
        return cls(
            volume_id=str(raw["volume_id"]),
            default_block_size=int(raw.get("default_block_size", 4096)),
            snapshots=snaps,
            source_path=source_path,
            source_digest=source_digest,
        )


@dataclass(frozen=True)
class ReadRequest:
    """按快照视图读取逻辑块区间 [start_lba, end_lba)。"""

    request_id: str
    view: str
    start_lba: int
    end_lba: int

    @property
    def lbas(self) -> list[int]:
        return list(range(self.start_lba, self.end_lba))

    @classmethod
    def from_dict(cls, raw: dict) -> "ReadRequest":
        return cls(
            request_id=str(raw["request_id"]),
            view=str(raw["view"]),
            start_lba=int(raw["start_lba"]),
            end_lba=int(raw["end_lba"]),
        )


@dataclass(frozen=True)
class ReaderEvent:
    """活动读者登记（register）或释放（release）。"""

    reader_id: str
    action: str
    view: str

    @classmethod
    def from_dict(cls, raw: dict) -> "ReaderEvent":
        return cls(reader_id=str(raw["reader_id"]), action=str(raw["action"]),
                   view=str(raw["view"]))


@dataclass(frozen=True)
class DeleteOrder:
    """一条快照删除指令。"""

    order_id: str
    sid: str

    @classmethod
    def from_dict(cls, raw: dict) -> "DeleteOrder":
        return cls(order_id=str(raw["order_id"]), sid=str(raw["sid"]))
