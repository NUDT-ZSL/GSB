"""卷映像装载与快照父链合法性校验。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .errors import CowError
from .models import Snapshot, Volume


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_volume(path: str | Path) -> Volume:
    """从固定样本文件装载卷映像，并执行全部父链合法性校验。

    本函数只读源文件，绝不修改卷映像。
    """

    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    digest = sha256_file(path)

    seen: set[str] = set()
    snapshots: dict[str, Snapshot] = {}
    for item in raw["snapshots"]:
        sid = str(item["sid"])
        if sid in seen:
            raise CowError(
                "E_DUPLICATE_SNAPSHOT",
                {"volume_id": raw.get("volume_id"), "snapshot_sid": sid,
                 "source_file": str(path)},
            )
        seen.add(sid)
        snapshots[sid] = Snapshot.from_dict(item)

    volume = Volume(
        volume_id=str(raw["volume_id"]),
        default_block_size=int(raw.get("default_block_size", 4096)),
        snapshots=snapshots,
        source_path=str(path),
        source_digest=digest,
    )
    validate_chain(volume)
    return volume


def validate_chain(volume: Volume) -> None:
    """父快照缺失 / 成环 / 根异常判定，给出具体定位，不静默截断。"""

    roots = [sid for sid, snap in volume.snapshots.items() if snap.is_root]
    if not roots:
        raise CowError("E_NO_ROOT", {"volume_id": volume.volume_id})
    if len(roots) > 1:
        raise CowError(
            "E_MULTI_ROOT",
            {"volume_id": volume.volume_id, "roots": sorted(roots)},
        )

    for sid, snap in volume.snapshots.items():
        if snap.parent is not None and snap.parent not in volume.snapshots:
            raise CowError(
                "E_PARENT_MISSING",
                {"volume_id": volume.volume_id, "snapshot_sid": sid,
                 "missing_parent": snap.parent},
            )

    for sid in volume.snapshots:
        chain: list[str] = []
        visiting: set[str] = set()
        current: str | None = sid
        while current is not None:
            if current in visiting:
                start = chain.index(current)
                cycle = chain[start:] + [current]
                raise CowError(
                    "E_PARENT_CYCLE",
                    {"volume_id": volume.volume_id, "from_snapshot": sid,
                     "cycle_path": cycle},
                )
            visiting.add(current)
            chain.append(current)
            current = volume.snapshots[current].parent


def ancestor_chain(volume: Volume, sid: str) -> list[str]:
    """从指定快照沿父链回溯到根，返回 [sid, parent, ..., root]。"""

    chain: list[str] = []
    current: str | None = sid
    visited: set[str] = set()
    while current is not None:
        if current in visited:  # 防御性：正常装载后不会发生
            raise CowError("E_PARENT_CYCLE",
                           {"from_snapshot": sid, "chain_prefix": chain})
        if current not in volume.snapshots:
            raise CowError("E_PARENT_MISSING",
                           {"snapshot_sid": current})
        visited.add(current)
        chain.append(current)
        current = volume.snapshots[current].parent
    return chain


def children_map(volume: Volume) -> dict[str, list[str]]:
    """返回父快照 -> 直接子快照编号列表。"""

    result: dict[str, list[str]] = {sid: [] for sid in volume.snapshots}
    for sid, snap in volume.snapshots.items():
        if snap.parent is not None:
            result[snap.parent].append(sid)
    for kids in result.values():
        kids.sort()
    return result
