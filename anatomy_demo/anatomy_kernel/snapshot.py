"""Versioned interaction snapshots with hierarchy-version guarding."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import SnapshotError

SNAPSHOT_FORMAT = "anatomy-kernel-snapshot/1"


@dataclass
class Snapshot:
    version: int
    hierarchy_version: str
    seed: int
    selection: str | None
    own_visible: dict[str, bool]
    own_opacity: dict[str, float]
    clip: dict[str, Any] | None
    label: str = ""
    format: str = SNAPSHOT_FORMAT

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "version": self.version,
            "hierarchy_version": self.hierarchy_version,
            "seed": self.seed,
            "label": self.label,
            "selection": self.selection,
            "own_visible": dict(self.own_visible),
            "own_opacity": dict(self.own_opacity),
            "clip": self.clip,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Snapshot":
        if not isinstance(data, dict):
            raise SnapshotError("快照内容不是 JSON 对象")
        if data.get("format") != SNAPSHOT_FORMAT:
            raise SnapshotError(
                f"快照格式版本不符: {data.get('format')!r} != {SNAPSHOT_FORMAT}",
                details={"expected_format": SNAPSHOT_FORMAT, "actual_format": data.get("format")},
            )
        return cls(
            version=int(data["version"]),
            hierarchy_version=str(data["hierarchy_version"]),
            seed=int(data.get("seed", 0)),
            selection=data.get("selection"),
            own_visible={k: bool(v) for k, v in data.get("own_visible", {}).items()},
            own_opacity={k: float(v) for k, v in data.get("own_opacity", {}).items()},
            clip=data.get("clip"),
            label=str(data.get("label", "")),
            format=str(data.get("format", SNAPSHOT_FORMAT)),
        )


class SnapshotStore:
    """In-memory version chain plus optional JSON files on disk."""

    def __init__(self, snapshot_dir: str | Path | None = None):
        self.snapshot_dir = Path(snapshot_dir) if snapshot_dir else None
        if self.snapshot_dir is not None:
            self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self._memory: dict[int, Snapshot] = {}

    def path_for(self, version: int) -> Path | None:
        if self.snapshot_dir is None:
            return None
        return self.snapshot_dir / f"snapshot_v{version:04d}.json"

    def save(self, snapshot: Snapshot) -> Path | None:
        self._memory[snapshot.version] = snapshot
        path = self.path_for(snapshot.version)
        if path is not None:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(path)
        return path

    def get(self, version: int) -> Snapshot | None:
        return self._memory.get(version)

    def versions(self) -> list[int]:
        return sorted(self._memory)

    def truncate_after(self, version: int) -> list[int]:
        removed = [v for v in list(self._memory) if v > version]
        for old_version in removed:
            self._memory.pop(old_version, None)
            path = self.path_for(old_version)
            if path is not None and path.exists():
                path.unlink()
        return removed

    def load_file(
        self,
        path: str | Path,
        expected_hierarchy_version: str,
        expected_seed: int | None = None,
    ) -> Snapshot:
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SnapshotError(
                f"快照文件无法读取: {path}: {exc}",
                details={"path": str(path)},
            ) from exc
        snapshot = Snapshot.from_dict(data)
        if snapshot.hierarchy_version != expected_hierarchy_version:
            raise SnapshotError(
                "快照中的器官层级定义版本与当前输入不符，拒绝加载过期快照",
                node="hierarchy_version",
                details={
                    "snapshot_hierarchy_version": snapshot.hierarchy_version,
                    "current_hierarchy_version": expected_hierarchy_version,
                    "snapshot_seed": snapshot.seed,
                    "current_seed": expected_seed,
                    "snapshot_path": str(path),
                },
            )
        if expected_seed is not None and snapshot.seed != expected_seed:
            raise SnapshotError(
                "快照种子与当前层级种子不一致，拒绝加载",
                node="seed",
                details={
                    "snapshot_seed": snapshot.seed,
                    "current_seed": expected_seed,
                },
            )
        self._memory[snapshot.version] = snapshot
        return snapshot
