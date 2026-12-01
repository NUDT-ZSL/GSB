"""快照文件的原子整体替换与统计对象版本变化识别。

快照采用“同目录临时文件 + fsync + os.replace”方式整体替换，
读者任何时刻读到的都是完整的新快照或完整的旧快照，不会看到半写文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_json(path: str | Path, payload: Any, *, indent: int = 2) -> Path:
    """把 payload 以 JSON 原子写入 path（整体替换）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        try:
            os.fchmod(fd, 0o644)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=indent, sort_keys=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise
    return path


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stats_version_map(payload: dict[str, Any]) -> dict[str, int]:
    """从快照载荷中提取 pair_id -> version 映射。"""
    versions: dict[str, int] = {}
    for obj in payload.get("stats_objects", []) or []:
        pair_id = obj.get("pair_id") or obj.get("stats_id")
        versions[pair_id] = int(obj["version"])
    if not versions and isinstance(payload.get("stats_versions"), dict):
        versions = {k: int(v) for k, v in payload["stats_versions"].items()}
    return versions


def detect_version_changes(
    old_payload: dict[str, Any] | None, new_payload: dict[str, Any]
) -> list[dict[str, Any]]:
    """对比新旧快照中统计对象版本号，返回变化清单。"""
    if not old_payload:
        return []
    old_versions = stats_version_map(old_payload)
    new_versions = stats_version_map(new_payload)
    changes: list[dict[str, Any]] = []
    for pair_id, new_version in sorted(new_versions.items()):
        old_version = old_versions.get(pair_id)
        if old_version is not None and old_version != new_version:
            changes.append(
                {
                    "pair_id": pair_id,
                    "from_version": old_version,
                    "to_version": new_version,
                    "stats_id": f"ST-{pair_id}-v{new_version}",
                }
            )
    return changes


def write_snapshot(
    path: str | Path, payload: dict[str, Any]
) -> dict[str, Any]:
    """整体替换快照，并在替换前识别统计对象版本号变化。

    返回写入元信息（路径、sha256、版本变化、是否存在旧快照）。
    """
    path = Path(path)
    old_payload: dict[str, Any] | None = None
    old_sha: str | None = None
    if path.exists():
        try:
            old_payload = read_json(path)
            old_sha = file_sha256(path)
        except (json.JSONDecodeError, OSError):
            old_payload = None

    changes = detect_version_changes(old_payload, payload)
    payload["snapshot_meta"] = {
        **(payload.get("snapshot_meta") or {}),
        "written_at": utc_now_iso(),
        "replace_mode": "atomic_temp_plus_os_replace",
        "previous_snapshot_sha256": old_sha,
        "version_changes_detected": changes,
    }
    atomic_write_json(path, payload)
    return {
        "snapshot_path": str(path),
        "snapshot_sha256": file_sha256(path),
        "existed_before": old_payload is not None,
        "version_changes": changes,
    }
