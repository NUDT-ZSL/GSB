"""Versioned route snapshots written as whole, immutable documents.

Layout::

    <snapshot_root>/<route_id>/index.json
    <snapshot_root>/<route_id>/v001/snapshot.json
    <snapshot_root>/<route_id>/v001/render_arrays.npz
    <snapshot_root>/<route_id>/v002/...

Each version directory is built in a temporary directory and atomically
renamed into place; existing version directories are never modified or
appended to. ``index.json`` is the only mutable metadata and is itself
replaced atomically as a whole document.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SnapshotStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def route_dir(self, route_id: str) -> Path:
        return self.root / route_id

    def index_path(self, route_id: str) -> Path:
        return self.route_dir(route_id) / "index.json"

    def list_versions(self, route_id: str) -> list[str]:
        base = self.route_dir(route_id)
        if not base.exists():
            return []
        return sorted(
            p.name for p in base.iterdir() if p.is_dir() and p.name.startswith("v") and len(p.name) == 4
        )

    def next_version(self, route_id: str) -> str:
        versions = self.list_versions(route_id)
        next_num = len(versions) + 1
        # Guard against gaps/manual copies.
        while f"v{next_num:03d}" in versions:
            next_num += 1
        return f"v{next_num:03d}"

    def save_snapshot(
        self,
        route_id: str,
        snapshot: dict[str, Any],
        arrays: dict[str, np.ndarray] | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        """Write a complete new version. Returns version metadata."""
        route_dir = self.route_dir(route_id)
        route_dir.mkdir(parents=True, exist_ok=True)
        version = version or self.next_version(route_id)
        target = route_dir / version
        if target.exists():
            raise FileExistsError(f"Snapshot version {version} already exists and is immutable: {target}")

        snapshot = dict(snapshot)
        snapshot["version"] = version
        snapshot["route_id"] = route_id
        snapshot["written_utc"] = _now_utc_iso()

        tmp_parent = route_dir
        tmp_dir = Path(tempfile.mkdtemp(prefix=f".{version}.tmp-", dir=tmp_parent))
        try:
            (tmp_dir / "snapshot.json").write_text(
                json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            if arrays:
                np.savez_compressed(tmp_dir / "render_arrays.npz", **arrays)
            os.rename(tmp_dir, target)
        except BaseException:
            # Best-effort cleanup of the staging directory.
            for child in sorted(tmp_dir.rglob("*"), reverse=True):
                try:
                    if child.is_file():
                        child.unlink()
                    elif child.is_dir():
                        child.rmdir()
                except OSError:
                    pass
            try:
                tmp_dir.rmdir()
            except OSError:
                pass
            raise

        index = self._read_index(route_id)
        index.setdefault("route_id", route_id)
        index.setdefault("versions", [])
        entry = {
            "version": version,
            "path": str(target.relative_to(self.root)),
            "snapshot_file": f"{version}/snapshot.json",
            "arrays_file": f"{version}/render_arrays.npz" if arrays else None,
            "written_utc": snapshot["written_utc"],
            "frame_count": snapshot.get("frame_count"),
            "input_fingerprint": snapshot.get("input_fingerprint"),
        }
        index["versions"] = [v for v in index["versions"] if v.get("version") != version]
        index["versions"].append(entry)
        index["versions"].sort(key=lambda v: v["version"])
        index["latest_version"] = version
        self._write_index_atomic(route_id, index)
        return entry

    def _read_index(self, route_id: str) -> dict[str, Any]:
        path = self.index_path(route_id)
        if not path.exists():
            return {"route_id": route_id, "versions": [], "latest_version": None}
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_index_atomic(self, route_id: str, index: dict[str, Any]) -> None:
        path = self.index_path(route_id)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)

    def load_snapshot(self, route_id: str, version: str) -> tuple[dict[str, Any], dict[str, np.ndarray] | None]:
        target = self.route_dir(route_id) / version
        snapshot_path = target / "snapshot.json"
        if not snapshot_path.exists():
            raise FileNotFoundError(f"No snapshot {route_id}/{version} at {snapshot_path}")
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        arrays_path = target / "render_arrays.npz"
        arrays: dict[str, np.ndarray] | None = None
        if arrays_path.exists():
            with np.load(arrays_path) as handle:
                arrays = {key: handle[key] for key in handle.files}
        return snapshot, arrays

    def snapshot_file_sha256(self, route_id: str, version: str) -> str:
        import hashlib

        path = self.route_dir(route_id) / version / "snapshot.json"
        digest = hashlib.sha256()
        digest.update(path.read_bytes())
        return digest.hexdigest()
