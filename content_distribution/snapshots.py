from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .util import atomic_write_json, digest, sha256_file


_SNAPSHOT_RE = re.compile(r"^snapshot-v(\d{6})\.json$")


class SnapshotError(RuntimeError):
    pass


class SnapshotStore:
    """Small atomic, versioned JSON snapshot store.

    No wall-clock value is written, so snapshots remain byte-for-byte stable
    for the same deterministic run.
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, version: int, body: dict[str, Any]) -> dict[str, Any]:
        if version < 1:
            raise SnapshotError("snapshot version must be positive")
        snapshot_digest = digest(body)
        document = {
            "snapshot_schema": "content-distribution-snapshot-envelope/v1",
            "snapshot_version": version,
            "digest": snapshot_digest,
            "body": body,
        }
        path = self.root / f"snapshot-v{version:06d}.json"
        atomic_write_json(path, document)
        latest = {
            "latest_version": version,
            "file": path.name,
            "digest": snapshot_digest,
        }
        atomic_write_json(self.root / "latest.json", latest)
        return latest

    def list_versions(self) -> list[int]:
        versions: list[int] = []
        for path in self.root.iterdir():
            match = _SNAPSHOT_RE.match(path.name)
            if match:
                versions.append(int(match.group(1)))
        return sorted(versions)

    def load_version(self, version: int) -> tuple[dict[str, Any], dict[str, Any]]:
        path = self.root / f"snapshot-v{version:06d}.json"
        if not path.exists():
            raise SnapshotError(f"snapshot version {version} not found")
        try:
            import json

            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SnapshotError(f"cannot read snapshot {path}: {exc}") from exc
        body = document.get("body")
        expected = document.get("digest")
        if not isinstance(body, dict) or not isinstance(expected, str):
            raise SnapshotError(f"malformed snapshot {path}")
        actual = digest(body)
        if actual != expected:
            raise SnapshotError(
                f"snapshot digest mismatch for version {version}: "
                f"expected {expected}, got {actual}"
            )
        metadata = {
            "file": path.name,
            "sha256": sha256_file(path),
            "digest": expected,
            "version": version,
        }
        return body, metadata

    def load_latest(self) -> tuple[dict[str, Any], dict[str, Any]]:
        versions = self.list_versions()
        if not versions:
            raise SnapshotError(f"no snapshots found in {self.root}")
        return self.load_version(versions[-1])

    def metadata(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for version in self.list_versions():
            body, metadata = self.load_version(version)
            rows.append(
                {
                    **metadata,
                    "mode": body.get("mode"),
                    "processed_event_count": body.get("processed_event_count"),
                    "logical_time": body.get("logical_time"),
                    "pair_count": len(body.get("pairs", {})),
                }
            )
        return rows
