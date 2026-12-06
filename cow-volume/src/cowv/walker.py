"""独立遍历参考实现。

与 :mod:`cowv.index` 完全隔离：不读取任何物化版本索引，
每次解析都从指定快照沿父链回溯，直接扫描原始块覆盖写记录，
取链路上最近一次覆盖该逻辑块的物理块。
"""

from __future__ import annotations

from .errors import CowError
from .loader import ancestor_chain
from .models import Overwrite, Volume


def reference_resolve(volume: Volume, view: str, lba: int) -> Overwrite | None:
    """沿父链逐快照扫描原始覆盖写，返回最近一次覆盖，未分配返回 None。"""

    if view not in volume.snapshots:
        raise CowError("E_VIEW_NOT_FOUND", {"view": view, "lba": lba})
    for sid in ancestor_chain(volume, view):
        ov = volume.snapshots[sid].own_block(lba)
        if ov is not None:
            return ov
    return None


def reference_view(volume: Volume, view: str) -> dict[int, Overwrite]:
    """从根沿覆盖写记录重算某快照视图的完整 lba -> 物理块映射。"""

    result: dict[int, Overwrite] = {}
    for sid in reversed(ancestor_chain(volume, view)):  # 根 -> 视图
        for ov in volume.snapshots[sid].overwrites:
            result[ov.lba] = ov
    return result


def reference_resolution(volume: Volume, view: str, lba: int,
                         reclaimed: set[str], deleted: set[str] | None = None):
    """与 VersionIndex.resolve 对齐结构的参考解析（含回收态判定）。"""

    if view not in volume.snapshots:
        raise CowError("E_VIEW_NOT_FOUND", {"view": view, "lba": lba})
    deleted = deleted or set()
    view_deleted = view in deleted
    ov = reference_resolve(volume, view, lba)
    if ov is None:
        return {"view": view, "lba": lba, "status": "unallocated",
                "block_id": None, "owner": None, "value": None,
                "size": None, "via": None, "view_deleted": view_deleted}
    if ov.block_id in reclaimed:
        return {"view": view, "lba": lba, "status": "reclaimed",
                "block_id": ov.block_id, "owner": ov.owner,
                "value": None, "size": None, "via": None,
                "view_deleted": view_deleted}
    via = "own" if ov.owner == view else "inherited"
    return {"view": view, "lba": lba, "status": "ok",
            "block_id": ov.block_id, "owner": ov.owner, "value": ov.value,
            "size": ov.size, "via": via, "view_deleted": view_deleted}
