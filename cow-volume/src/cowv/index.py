"""增量维护的版本索引与逐块版本解析。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .errors import CowError
from .loader import ancestor_chain
from .models import Overwrite, Volume


@dataclass(frozen=True)
class Resolution:
    """单个逻辑块在某快照视图下的解析结果。"""

    view: str
    lba: int
    status: str  # ok | unallocated | reclaimed
    block_id: Optional[str] = None
    owner: Optional[str] = None
    value: Optional[str] = None
    size: Optional[int] = None
    via: Optional[str] = None  # own（本快照覆盖）| inherited（沿父链回落）
    view_deleted: bool = False

    def to_dict(self) -> dict:
        return {
            "view": self.view,
            "lba": self.lba,
            "status": self.status,
            "block_id": self.block_id,
            "owner": self.owner,
            "value": self.value,
            "size": self.size,
            "via": self.via,
            "view_deleted": self.view_deleted,
        }


class VersionIndex:
    """为每份快照物化完整 lba -> 物理块映射，并支持逐块解析。"""

    def __init__(self, volume: Volume) -> None:
        self.volume = volume
        self.mapping: dict[str, dict[int, str]] = {}
        self.blocks: dict[str, Overwrite] = {}
        self._build()

    def _build(self) -> None:
        # 逻辑时刻仅用于声明性排序；物化按父链增量复制，保证可回溯。
        order = sorted(self.volume.snapshots.values(),
                       key=lambda s: (s.logical_time, s.sid))
        for snap in order:
            if snap.is_root:
                parent_map: dict[int, str] = {}
            else:
                parent_map = dict(self.mapping[snap.parent])
            for ov in snap.overwrites:
                parent_map[ov.lba] = ov.block_id
                self.blocks[ov.block_id] = ov
            self.mapping[snap.sid] = parent_map

    def chain(self, sid: str) -> list[str]:
        return ancestor_chain(self.volume, sid)

    def resolve(self, view: str, lba: int, deleted: set[str],
                reclaimed: set[str]) -> Resolution:
        if view not in self.volume.snapshots:
            raise CowError("E_VIEW_NOT_FOUND",
                           {"view": view, "lba": lba})
        view_deleted = view in deleted
        block_id = self.mapping[view].get(lba)
        if block_id is None:
            return Resolution(view=view, lba=lba, status="unallocated",
                              view_deleted=view_deleted)
        ov = self.blocks[block_id]
        if block_id in reclaimed:
            return Resolution(
                view=view, lba=lba, status="reclaimed", block_id=block_id,
                owner=ov.owner, value=None, size=None, via=None,
                view_deleted=view_deleted)
        via = "own" if ov.owner == view else "inherited"
        return Resolution(view=view, lba=lba, status="ok",
                          block_id=block_id, owner=ov.owner, value=ov.value,
                          size=ov.size, via=via, view_deleted=view_deleted)

    def resolve_range(self, view: str, start_lba: int, end_lba: int,
                      deleted: set[str], reclaimed: set[str]) -> list[Resolution]:
        return [self.resolve(view, lba, deleted, reclaimed)
                for lba in range(start_lba, end_lba)]

    def all_lbas(self) -> list[int]:
        lbas = {ov.lba for ov in self.blocks.values()}
        return sorted(lbas)


def build_version_index(volume: Volume) -> VersionIndex:
    return VersionIndex(volume)
