"""Versioned result snapshots and stale-snapshot rejection (requirement 8).

A snapshot records the concentration-field version and the light-config
version together with the full illuminance / transmittance / visibility
results and recommendations.  Loading an old snapshot against a revised
scene raises ``E_SNAP`` instead of silently treating stale illuminance as
current for plan comparison.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import SNAPSHOT_SCHEMA
from .errors import SnapshotStaleError

SNAPSHOT_FILE = "snapshot.json"
SNAPSHOT_MANIFEST_FILE = "snapshot_manifest.json"

VERSION_KEYS = ("smoke_version", "light_config_version", "scene_version")


def canonical_hash(record: dict[str, Any]) -> str:
    payload = json.dumps(record, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_snapshot(*, scene_versions: dict[str, str], seed: int,
                   config: dict[str, Any], summary: dict[str, Any],
                   patch_rows: list[dict[str, Any]],
                   viewpoint_rows: list[dict[str, Any]],
                   segments: list[dict[str, Any]],
                   recommendations: list[dict[str, Any]],
                   transmittance_summary: dict[str, Any],
                   report_files: dict[str, str] | None = None) -> dict[str, Any]:
    core = {
        "scene_versions": scene_versions,
        "seed": seed,
        "config": config,
        "summary": summary,
        "patch_illuminance": patch_rows,
        "viewpoint_illuminance": viewpoint_rows,
        "visibility_segments": segments,
        "recommendations": recommendations,
        "transmittance_summary": transmittance_summary,
    }
    record = {
        "schema": SNAPSHOT_SCHEMA,
        "created_at_utc": utc_now_iso(),
        "versions": dict(scene_versions),
        "result_core": core,
        "artifact_files": report_files or {},
    }
    record["canonical_sha256"] = canonical_hash(core)
    return record


def write_snapshot(run_dir: str | Path, record: dict[str, Any]) -> Path:
    out = Path(run_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / SNAPSHOT_FILE
    with path.open("w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    manifest = {
        "schema": "smoke-egress-snapshot-manifest/v1",
        "snapshot_file": SNAPSHOT_FILE,
        "snapshot_sha256": file_sha256(path),
        "canonical_core_sha256": record.get("canonical_sha256"),
        "versions": record.get("versions", {}),
        "written_at_utc": utc_now_iso(),
    }
    with (out / SNAPSHOT_MANIFEST_FILE).open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return path


def load_snapshot(snapshot_path: str | Path) -> dict[str, Any]:
    path = Path(snapshot_path)
    if not path.is_file():
        raise FileNotFoundError(f"snapshot not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def assert_snapshot_current(snapshot: dict[str, Any],
                            current_versions: dict[str, str]) -> None:
    """Raise ``E_SNAP`` when the snapshot versions predate the current scene."""
    if snapshot.get("schema") != SNAPSHOT_SCHEMA:
        raise SnapshotStaleError(
            f"快照 schema 不匹配: {snapshot.get('schema')} != {SNAPSHOT_SCHEMA}",
            details={"snapshot_schema": snapshot.get("schema")})
    old_versions = snapshot.get("versions", {})
    mismatches = []
    for key in VERSION_KEYS:
        old = old_versions.get(key, "")
        new = current_versions.get(key, "")
        if old != new:
            mismatches.append({"version_key": key, "snapshot": old, "current": new})
    if mismatches:
        detail = "; ".join(
            f"{m['version_key']}: 快照={m['snapshot'] or '∅'} 当前={m['current'] or '∅'}"
            for m in mismatches)
        raise SnapshotStaleError(
            "快照版本已过期，拒绝把旧照度结果当作当前方案依据（E_SNAP）：" + detail,
            details={"mismatches": mismatches,
                     "snapshot_versions": old_versions,
                     "current_versions": current_versions})


def check_snapshot_against_scene(snapshot_path: str | Path,
                                 scene_dir: str | Path) -> dict[str, Any]:
    """Load a snapshot and the current scene versions; return a freshness report
    or raise :class:`SnapshotStaleError`."""
    from .schema import load_versions

    snapshot = load_snapshot(snapshot_path)
    current = load_versions(scene_dir)
    assert_snapshot_current(snapshot, current)
    return {
        "fresh": True,
        "snapshot": str(snapshot_path),
        "versions": current,
        "canonical_sha256": snapshot.get("canonical_sha256"),
    }
