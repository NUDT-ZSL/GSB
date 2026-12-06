"""独立遍历参考实现与增量版本索引的逐块比对。"""

from __future__ import annotations

from .index import VersionIndex
from .models import ReadRequest, Volume
from .walker import reference_resolution

_COMPARED_FIELDS = ("status", "block_id", "owner", "value", "size", "via",
                    "view_deleted")


def _compare_one(volume: Volume, index: VersionIndex, view: str, lba: int,
                 deleted: set[str], reclaimed: set[str]) -> dict | None:
    actual = index.resolve(view, lba, deleted, reclaimed).to_dict()
    expected = reference_resolution(volume, view, lba, reclaimed, deleted)
    diffs = {
        field: {"index": actual.get(field), "reference": expected.get(field)}
        for field in _COMPARED_FIELDS
        if actual.get(field) != expected.get(field)
    }
    if not diffs:
        return None
    return {"view": view, "lba": lba, "diffs": diffs}


def cross_check(volume: Volume, index: VersionIndex,
                requests: list[ReadRequest], deleted: set[str],
                reclaimed: set[str]) -> dict:
    """逐块比对，输出不一致块清单及其所属快照、请求与区间。"""

    mismatches: list[dict] = []
    covered: list[dict] = []

    for request in requests:
        if request.view not in volume.snapshots:
            covered.append({"request_id": request.request_id,
                            "view": request.view,
                            "range": [request.start_lba, request.end_lba],
                            "blocks_compared": 0,
                            "note": "E_VIEW_NOT_FOUND：无视图可比对"})
            continue
        block_count = 0
        for lba in request.lbas:
            block_count += 1
            mismatch = _compare_one(volume, index, request.view, lba,
                                    deleted, reclaimed)
            if mismatch:
                mismatch.update({
                    "request_id": request.request_id,
                    "range": [request.start_lba, request.end_lba],
                })
                mismatches.append(mismatch)
        covered.append({"request_id": request.request_id, "view": request.view,
                        "range": [request.start_lba, request.end_lba],
                        "blocks_compared": block_count})

    full_view_blocks = 0
    for sid in sorted(volume.snapshots):
        for lba in index.all_lbas():
            full_view_blocks += 1
            mismatch = _compare_one(volume, index, sid, lba, deleted, reclaimed)
            if mismatch:
                mismatch.update({"request_id": None,
                                 "range": "full_view_audit", "note": "全视图审计"})
                mismatches.append(mismatch)

    return {
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "request_coverage": covered,
        "full_view_blocks_compared": full_view_blocks,
    }
