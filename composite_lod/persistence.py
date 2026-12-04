from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .paths import PROJECT_ROOT, write_json_atomic
from .pngio import write_png


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def relative_to_project(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path)


@dataclass
class RoundSnapshotWriter:
    campaign_dir: Path
    round_config: dict[str, Any]

    def __post_init__(self) -> None:
        self.campaign_dir.mkdir(parents=True, exist_ok=True)
        self.round_id = str(self.round_config["round_id"])
        self.final_dir = self.campaign_dir / self.round_id
        staging_root = PROJECT_ROOT / "output" / ".staging"
        staging_root.mkdir(parents=True, exist_ok=True)
        self.staging_dir = staging_root / f"{self.round_id}-{uuid.uuid4().hex[:12]}"
        self.staging_dir.mkdir(parents=True, exist_ok=False)

    def path(self, relative_path: str | Path) -> Path:
        path = self.staging_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write_json(self, relative_path: str, payload: Any) -> Path:
        path = self.path(relative_path)
        write_json_atomic(path, payload)
        return path

    def write_text(self, relative_path: str, text: str) -> Path:
        path = self.path(relative_path)
        path.write_text(text, encoding="utf-8")
        return path

    def write_png(self, relative_path: str, image: np.ndarray) -> Path:
        path = self.path(relative_path)
        write_png(path, image)
        return path

    def write_npz(self, relative_path: str, **arrays: np.ndarray) -> Path:
        path = self.path(relative_path)
        np.savez_compressed(path, **arrays)
        return path

    def build_manifest(self) -> dict[str, Any]:
        files: list[dict[str, Any]] = []
        for path in sorted(self.staging_dir.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(self.staging_dir).as_posix()
            if relative in {"manifest.json", "integrity_verified.json"}:
                continue
            files.append(
                {
                    "path": relative,
                    "size_bytes": int(path.stat().st_size),
                    "sha256": sha256_file(path),
                }
            )
        return {
            "schema": "composite-lod-round-manifest/v1",
            "round_id": self.round_id,
            "label": self.round_config.get("label", self.round_id),
            "threshold_px": float(self.round_config["threshold_px"]),
            "created_at_utc": now_utc_iso(),
            "file_count": len(files),
            "files": files,
        }

    def finalize(self, extra_manifest: dict[str, Any] | None = None) -> Path:
        manifest = self.build_manifest()
        if extra_manifest:
            manifest.update(extra_manifest)
        manifest_path = self.staging_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        verify_manifest(self.staging_dir, manifest)
        integrity = {
            "schema": "composite-lod-integrity/v1",
            "status": "complete",
            "verified_at_utc": now_utc_iso(),
            "manifest_sha256": sha256_file(manifest_path),
            "file_count": manifest["file_count"],
        }
        (self.staging_dir / "integrity_verified.json").write_text(
            json.dumps(integrity, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if self.final_dir.exists():
            raise FileExistsError(f"round snapshot already exists: {self.final_dir}")
        os.rename(self.staging_dir, self.final_dir)
        verify_round_directory(self.final_dir)
        return self.final_dir

    def discard(self) -> None:
        if self.staging_dir.exists():
            shutil.rmtree(self.staging_dir)


def verify_manifest(round_dir: Path, manifest: dict[str, Any]) -> None:
    round_dir = Path(round_dir)
    for entry in manifest.get("files", []):
        path = round_dir / entry["path"]
        if not path.is_file():
            raise FileNotFoundError(f"missing snapshot file: {path}")
        actual_size = path.stat().st_size
        if actual_size != int(entry["size_bytes"]):
            raise AssertionError(f"size mismatch for {entry['path']}")
        actual_hash = sha256_file(path)
        if actual_hash != entry["sha256"]:
            raise AssertionError(f"checksum mismatch for {entry['path']}")


def load_manifest(round_dir: str | Path) -> dict[str, Any]:
    round_dir = Path(round_dir)
    with (round_dir / "manifest.json").open("r", encoding="utf-8") as handle:
        return json.load(handle)


def verify_round_directory(round_dir: str | Path) -> dict[str, Any]:
    round_dir = Path(round_dir)
    manifest = load_manifest(round_dir)
    verify_manifest(round_dir, manifest)
    integrity_path = round_dir / "integrity_verified.json"
    if not integrity_path.is_file():
        raise FileNotFoundError(f"missing integrity marker: {integrity_path}")
    with integrity_path.open("r", encoding="utf-8") as handle:
        integrity = json.load(handle)
    if integrity.get("status") != "complete":
        raise AssertionError("round integrity marker is not complete")
    records_path = round_dir / "selection_records.json"
    with records_path.open("r", encoding="utf-8") as handle:
        records = json.load(handle)
    if len(records.get("frames", [])) == 0:
        raise AssertionError("selection records contain no frames")
    return {"manifest": manifest, "integrity": integrity, "records": records}


def atomic_write_json(path: str | Path, payload: Any) -> Path:
    path = Path(path)
    write_json_atomic(path, payload)
    return path
