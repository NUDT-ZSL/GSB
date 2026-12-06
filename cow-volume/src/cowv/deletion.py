"""快照删除指令裁决、引用释放与延迟回收归属表。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .errors import CowError
from .loader import ancestor_chain, children_map
from .models import Volume
from .refs import BlockRef, compute_refs, reclaimable_blocks
from .index import VersionIndex


@dataclass
class Adjudication:
    order_id: str
    sid: str
    allowed: bool
    code: str  # OK 或 E_xxx
    reason: str
    blocking_children: list[str] = field(default_factory=list)
    blocking_readers: list[str] = field(default_factory=list)
    reclaimed_block_ids: list[str] = field(default_factory=list)
    reclaimed_bytes: int = 0
    deferred: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "order_id": self.order_id, "sid": self.sid,
            "allowed": self.allowed, "code": self.code, "reason": self.reason,
            "blocking_children": self.blocking_children,
            "blocking_readers": self.blocking_readers,
            "reclaimed_block_ids": self.reclaimed_block_ids,
            "reclaimed_bytes": self.reclaimed_bytes,
            "deferred_reclaim": self.deferred,
        }


def _depth(volume: Volume, sid: str) -> int:
    return len(ancestor_chain(volume, sid)) - 1


def adjudicate_batch(volume: Volume, index: VersionIndex,
                     orders: list, deleted: set[str],
                     active_readers: dict[str, str],
                     deferred_table: list[dict],
                     reclaimed_holder: dict[str, set[str]]
                     ) -> tuple[list[Adjudication], dict[str, BlockRef]]:
    """按父子依赖顺序裁决一批删除指令。

    排序规则：父链深度深者（子）先裁决，保证删除多份互有父子关系的
    快照时先释放子快照引用，再处理父快照。
    """

    kids = children_map(volume)
    ordered = sorted(orders, key=lambda o: (-_depth(volume, o.sid), o.order_id)
                     if o.sid in volume.snapshots else (0, o.order_id))
    results: list[Adjudication] = []
    refs = compute_refs(volume, index, deleted, active_readers)

    for order in ordered:
        sid = order.sid
        if sid not in volume.snapshots:
            results.append(Adjudication(
                order.order_id, sid, False, "E_SNAPSHOT_NOT_FOUND",
                "删除指令引用了不存在的快照编号",
            ))
            continue
        if sid in deleted:
            results.append(Adjudication(
                order.order_id, sid, False, "E_SNAPSHOT_DELETED",
                "目标快照已被删除，不得重复回收",
            ))
            continue

        live_children = sorted(k for k in kids[sid] if k not in deleted)
        blocking_readers = sorted(
            reader_id for reader_id, view in active_readers.items() if view == sid
        )
        if live_children:
            results.append(Adjudication(
                order.order_id, sid, False, "E_DELETE_BLOCKED_CHILD",
                "存在未删除子快照", blocking_children=live_children,
            ))
            continue
        if blocking_readers:
            results.append(Adjudication(
                order.order_id, sid, False, "E_DELETE_BLOCKED_READER",
                "存在以该快照视图登记的活动读者",
                blocking_readers=blocking_readers,
            ))
            continue

        deleted.add(sid)
        refs = compute_refs(volume, index, deleted, active_readers)
        already_reclaimed = set(reclaimed_holder["ids"])
        freed = reclaimable_blocks(refs, deleted, already_reclaimed)
        freed_bytes = sum(refs[bid].overwrite.size for bid in freed)
        deferred_entries = []
        for bid in freed:
            ov = refs[bid].overwrite
            entry = {
                "block_id": bid, "owner_snapshot": ov.owner, "lba": ov.lba,
                "size": ov.size, "freed_by_order": order.order_id,
                "freed_by_snapshot": sid,
            }
            deferred_table.append(entry)
            deferred_entries.append(entry)
            already_reclaimed.add(bid)
        reclaimed_holder["ids"] = already_reclaimed
        results.append(Adjudication(
            order.order_id, sid, True, "OK", "允许删除",
            reclaimed_block_ids=freed, reclaimed_bytes=freed_bytes,
            deferred=deferred_entries,
        ))

    return results, refs
