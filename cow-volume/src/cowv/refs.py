"""物理块引用计数与保留依据核算。

引用来源只有两类：
1. 仍存活（未删除）的快照视图能看到该物理块（含沿父链继承）；
2. 以某快照视图登记的活动读者，该视图当前解析到的每个物理块各计一次。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .index import VersionIndex
from .models import Overwrite, Volume


@dataclass
class BlockRef:
    block_id: str
    overwrite: Overwrite
    snapshot_refs: list[str] = field(default_factory=list)
    reader_refs: list[str] = field(default_factory=list)

    @property
    def refcount(self) -> int:
        return len(self.snapshot_refs) + len(self.reader_refs)

    @property
    def reclaimable(self) -> bool:
        return self.refcount == 0

    def reason(self) -> dict:
        if self.reclaimable:
            return {"kept": False, "reason": "no_live_reference",
                    "snapshot_refs": [], "reader_refs": []}
        parts = []
        if self.snapshot_refs:
            parts.append("存活快照视图引用: " + ",".join(self.snapshot_refs))
        if self.reader_refs:
            parts.append("活动读者引用: " + ",".join(self.reader_refs))
        return {"kept": True, "reason": "；".join(parts),
                "snapshot_refs": sorted(self.snapshot_refs),
                "reader_refs": sorted(self.reader_refs)}


def compute_refs(volume: Volume, index: VersionIndex,
                 deleted: set[str], active_readers: dict[str, str]
                 ) -> dict[str, BlockRef]:
    """按当前存活快照与活动读者重算全部物理块引用计数。"""

    refs: dict[str, BlockRef] = {
        bid: BlockRef(block_id=bid, overwrite=ov)
        for bid, ov in sorted(index.blocks.items())
    }

    live = sorted(sid for sid in volume.snapshots if sid not in deleted)
    for sid in live:
        for bid in index.mapping[sid].values():
            refs[bid].snapshot_refs.append(sid)

    for reader_id, view in sorted(active_readers.items()):
        if view not in volume.snapshots or view in deleted:
            continue  # 正常裁决下不会发生：带活动读者的视图禁止删除
        for bid in index.mapping[view].values():
            refs[bid].reader_refs.append(reader_id)

    return refs


def reclaimable_blocks(refs: dict[str, BlockRef], deleted: set[str],
                       already_reclaimed: set[str] | None = None) -> list[str]:
    """已删除快照独占且无任何存活引用的物理块，按 block_id 排序。"""

    already_reclaimed = already_reclaimed or set()
    result = []
    for bid, entry in refs.items():
        if (entry.overwrite.owner in deleted and entry.reclaimable
                and bid not in already_reclaimed):
            result.append(bid)
    return sorted(result)
