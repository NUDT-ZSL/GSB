"""卷空间账目：逐快照覆盖数、引用计数、仍被引用块数与可回收字节。"""

from __future__ import annotations

from .deletion import Adjudication
from .index import VersionIndex
from .models import Volume
from .refs import BlockRef


def build_accounts(volume: Volume, index: VersionIndex,
                   refs: dict[str, BlockRef], deleted: set[str],
                   reclaimed: set[str],
                   adjudications: list[Adjudication]) -> dict:
    """汇总可核对的卷空间账目。"""

    per_snapshot: list[dict] = []
    total_reclaimed_by_snapshots = 0

    for sid in sorted(volume.snapshots):
        snap = volume.snapshots[sid]
        own_ids = [ov.block_id for ov in snap.overwrites]
        live_own = [bid for bid in own_ids if bid in refs]
        reclaimed_own = [bid for bid in own_ids if bid in reclaimed]
        referenced_block_count = sum(
            1 for bid in live_own if refs[bid].refcount > 0)
        refcount_sum = sum(refs[bid].refcount for bid in live_own)
        reclaimed_bytes = sum(index.blocks[bid].size for bid in reclaimed_own)
        total_reclaimed_by_snapshots += reclaimed_bytes
        per_snapshot.append({
            "snapshot_sid": sid,
            "status": "deleted" if sid in deleted else "live",
            "overwrite_count": len(own_ids),
            "referenced_block_count": referenced_block_count,
            "refcount_sum": refcount_sum,
            "reclaimed_block_count": len(reclaimed_own),
            "reclaimed_bytes": reclaimed_bytes,
        })

    reclaimed_bytes_global = sum(index.blocks[bid].size for bid in reclaimed)
    order_reclaimed_sum = sum(item.reclaimed_bytes for item in adjudications)

    # 账目恒等式：逐快照回收字节之和 == 已回收块按实际大小累计
    #             == 各删除指令释放字节之和。
    invariant_ok = (
        total_reclaimed_by_snapshots == reclaimed_bytes_global
        and order_reclaimed_sum == reclaimed_bytes_global
    )

    totals = {
        "snapshot_count": len(volume.snapshots),
        "live_snapshot_count": sum(1 for sid in volume.snapshots if sid not in deleted),
        "deleted_snapshot_count": len(deleted),
        "physical_block_count": len(index.blocks),
        "reclaimed_block_count": len(reclaimed),
        "reclaimed_bytes": reclaimed_bytes_global,
        "reclaimable_now_bytes": sum(
            entry.overwrite.size for bid, entry in refs.items()
            if entry.reclaimable and bid not in reclaimed
        ),
        "reclaimed_bytes_sum_per_snapshot": total_reclaimed_by_snapshots,
        "reclaimed_bytes_sum_per_order": order_reclaimed_sum,
        "space_invariant_ok": invariant_ok,
    }
    return {"per_snapshot": per_snapshot, "totals": totals}


def block_ledger(refs: dict[str, BlockRef],
                 reclaimed: set[str] | None = None) -> list[dict]:
    """输出每个仍在台账中的物理块及其保留依据。"""

    reclaimed = reclaimed or set()
    ledger = []
    for bid, entry in sorted(refs.items()):
        ov = entry.overwrite
        item = {
            "block_id": bid, "owner_snapshot": ov.owner, "lba": ov.lba,
            "size": ov.size, "refcount": entry.refcount,
            "reclaimed": bid in reclaimed,
        }
        item.update(entry.reason())
        ledger.append(item)
    return ledger
