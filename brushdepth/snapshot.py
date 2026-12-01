"""Per-hole review snapshots and deterministic re-run auditing (requirement 7).

Each hole gets a JSON snapshot containing its classification label, the
diffusion source-pixel set (observed neighbours + skeleton anchors with
values/roles) and the repaired depth at every hole pixel.  A run-level
manifest records canonical SHA-256 hashes; re-running the same configuration and
comparing hashes detects any non-determinism and raises ``E_SNAP``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .diffusion import HoleFill
from .errors import SnapshotError

SNAPSHOT_MANIFEST_NAME = "snapshot_manifest.json"


def canonical_hash(record: dict[str, Any]) -> str:
    payload = json.dumps(record, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_snapshot_record(sample_id: str, fill: HoleFill) -> dict[str, Any]:
    record = fill.to_snapshot_record(sample_id)
    record["canonical_sha256"] = canonical_hash(record)
    return record


def write_snapshots(run_dir: str | Path, sample_id: str,
                    fills: list[HoleFill]) -> dict[str, dict[str, Any]]:
    """Write one JSON snapshot per hole; return mapping key -> hash info."""
    run_path = Path(run_dir)
    snapshot_dir = run_path / "snapshots" / sample_id
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    entries: dict[str, dict[str, Any]] = {}
    for fill in fills:
        record = build_snapshot_record(sample_id, fill)
        path = snapshot_dir / f"{fill.hole_id}.json"
        with path.open("w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        key = f"{sample_id}/{fill.hole_id}"
        entries[key] = {
            "path": str(path.relative_to(run_path)),
            "file_sha256": file_sha256(path),
            "canonical_sha256": record["canonical_sha256"],
            "kind": fill.kind,
            "owner_stroke": fill.diffusion_owner,
            "area_pixels": len(fill.filled_depth),
        }
    return entries


def write_snapshot_manifest(run_dir: str | Path, config_hash: str,
                           entries_by_sample: dict[str, dict[str, dict[str, Any]]]) -> Path:
    run_path = Path(run_dir)
    snapshots: dict[str, Any] = {}
    for sample_id, entries in entries_by_sample.items():
        for key, info in entries.items():
            snapshots[key] = info
    manifest = {
        "schema": "brushdepth-snapshot-manifest/v1",
        "config_hash": config_hash,
        "snapshot_count": len(snapshots),
        "snapshots": snapshots,
    }
    path = run_path / SNAPSHOT_MANIFEST_NAME
    with path.open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return path


def load_snapshot_manifest(run_dir: str | Path) -> dict[str, Any]:
    path = Path(run_dir) / SNAPSHOT_MANIFEST_NAME
    if not path.is_file():
        raise FileNotFoundError(f"snapshot manifest not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def retrieve_snapshot(run_dir: str | Path, sample_id: str, hole_id: str) -> dict[str, Any]:
    """Retrieve a snapshot by sample id and hole id (accepts ``H01`` or ``01``)."""
    run_path = Path(run_dir)
    normalized = hole_id.strip().upper()
    candidates = [normalized]
    if normalized.isdigit():
        candidates.append(f"H{int(normalized):02d}")
    manifest = load_snapshot_manifest(run_path)
    for key, info in manifest["snapshots"].items():
        key_sample, key_hole = key.split("/", 1)
        if key_sample == sample_id and key_hole.upper() in candidates:
            path = run_path / info["path"]
            with path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
    available = sorted(k for k in manifest["snapshots"] if k.startswith(f"{sample_id}/"))
    raise KeyError(f"snapshot not found for sample={sample_id!r} hole={hole_id!r}; "
                   f"available: {available}")


def compare_snapshot_hashes(first_manifest: dict[str, Any],
                            rerun_manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Compare two snapshot manifests; return mismatch records (empty = consistent)."""
    mismatches: list[dict[str, Any]] = []
    first = first_manifest.get("snapshots", {})
    rerun = rerun_manifest.get("snapshots", {})
    keys = sorted(set(first) | set(rerun))
    for key in keys:
        a = first.get(key)
        b = rerun.get(key)
        if a is None or b is None:
            mismatches.append({"key": key, "problem": "missing in one run",
                               "first": bool(a), "rerun": bool(b)})
            continue
        if a.get("canonical_sha256") != b.get("canonical_sha256"):
            mismatches.append({
                "key": key,
                "problem": "canonical snapshot hash differs",
                "first_canonical_sha256": a.get("canonical_sha256"),
                "rerun_canonical_sha256": b.get("canonical_sha256"),
            })
        elif a.get("file_sha256") != b.get("file_sha256"):
            mismatches.append({
                "key": key,
                "problem": "snapshot file bytes differ despite equal canonical content",
                "first_file_sha256": a.get("file_sha256"),
                "rerun_file_sha256": b.get("file_sha256"),
            })
    if first_manifest.get("config_hash") != rerun_manifest.get("config_hash"):
        mismatches.append({
            "key": "<config>",
            "problem": "config hash differs between runs",
            "first_config_hash": first_manifest.get("config_hash"),
            "rerun_config_hash": rerun_manifest.get("config_hash"),
        })
    return mismatches


def assert_snapshots_consistent(first_manifest: dict[str, Any],
                                rerun_manifest: dict[str, Any]) -> None:
    mismatches = compare_snapshot_hashes(first_manifest, rerun_manifest)
    if mismatches:
        raise SnapshotError(
            f"snapshot re-run mismatch detected ({len(mismatches)} item(s)); refusing E_SNAP",
            mismatches=mismatches)
