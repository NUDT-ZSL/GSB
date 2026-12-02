"""Versioned configuration and shadow-map snapshot store with rollback."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AppConfig, canonical_config_json, config_to_dict, load_config
from .io_utils import ensure_dir, write_json


SNAPSHOT_FILES = [
    "config.resolved.json",
    "split_table.csv",
    "transition_bands.csv",
    "allocation_table.csv",
    "seam_metrics.json",
    "seam_metrics.csv",
    "seam_violations.json",
    "diagnostic.txt",
    "diagnostic_grid.txt",
    "pipeline_report.json",
    "cache_manifest.json",
    "trajectory_split.csv",
]


@dataclass
class SnapshotVersion:
    version_id: str
    config_hash: str
    path: Path
    created_at: str
    reused: bool
    config: AppConfig


class SnapshotStore:
    def __init__(self, root: str | Path):
        self.root = ensure_dir(root)
        self.index_path = self.root / "index.json"
        if not self.index_path.exists():
            write_json(self.index_path, {"versions": []})

    def _read_index(self) -> dict[str, Any]:
        with self.index_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def _write_index(self, index: dict[str, Any]) -> None:
        write_json(self.index_path, index)

    @staticmethod
    def fingerprint(config: AppConfig) -> str:
        return hashlib.sha256(canonical_config_json(config).encode("utf-8")).hexdigest()

    def list_versions(self) -> list[dict[str, Any]]:
        return self._read_index().get("versions", [])

    def find_by_hash(self, config_hash: str) -> dict[str, Any] | None:
        for version in self.list_versions():
            if version.get("config_hash") == config_hash:
                return version
        return None

    def save_from_output(self, config: AppConfig, output_dir: str | Path) -> SnapshotVersion:
        output = Path(output_dir)
        config_hash = self.fingerprint(config)
        existing = self.find_by_hash(config_hash)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if existing is not None:
            version_path = Path(existing["path"])
            for filename in SNAPSHOT_FILES:
                source = output / filename
                if source.exists():
                    shutil.copy2(source, version_path / filename)
            shadow_source = output / "shadow_maps"
            shadow_target = version_path / "shadow_maps"
            if shadow_source.exists():
                if shadow_target.exists():
                    shutil.rmtree(shadow_target)
                shutil.copytree(shadow_source, shadow_target)
            existing["last_saved_at"] = timestamp
            existing["last_output_dir"] = str(output)
            self._write_index(self._read_index())
            return SnapshotVersion(
                version_id=existing["version_id"],
                config_hash=config_hash,
                path=version_path,
                created_at=existing["created_at"],
                reused=True,
                config=load_config(version_path / "config.resolved.json"),
            )

        index = self._read_index()
        version_number = len(index["versions"]) + 1
        version_id = f"v{version_number:04d}"
        directory_name = f"{version_id}_{config_hash[:8]}"
        version_path = ensure_dir(self.root / directory_name)
        write_json(version_path / "config.resolved.json", config_to_dict(config))
        for filename in SNAPSHOT_FILES:
            source = output / filename
            if source.exists():
                shutil.copy2(source, version_path / filename)
        shadow_source = output / "shadow_maps"
        if shadow_source.exists():
            shutil.copytree(shadow_source, version_path / "shadow_maps")
        overlay = output / "diagnostic_overlay.png"
        if overlay.exists():
            shutil.copy2(overlay, version_path / "diagnostic_overlay.png")
        frame_image = output / "frame_shadow.png"
        if frame_image.exists():
            shutil.copy2(frame_image, version_path / "frame_shadow.png")

        record = {
            "version_id": version_id,
            "config_hash": config_hash,
            "path": str(version_path),
            "created_at": timestamp,
            "last_saved_at": timestamp,
            "seed": config.seed,
            "frame_index": config.frame_index,
            "transition_width": config.cascades.transition_width,
            "budget_pixels": config.cascades.budget_pixels,
            "level_budget_pixels": config.cascades.level_budget_pixels,
        }
        index["versions"].append(record)
        self._write_index(index)
        return SnapshotVersion(
            version_id=version_id,
            config_hash=config_hash,
            path=version_path,
            created_at=timestamp,
            reused=False,
            config=config,
        )

    def resolve_version(self, version_id: str) -> Path:
        for record in self.list_versions():
            if record["version_id"] == version_id:
                path = Path(record["path"])
                if not path.exists():
                    raise FileNotFoundError(f"Snapshot directory missing: {path}")
                return path
        raise KeyError(f"Unknown snapshot version: {version_id}")

    def rollback(self, version_id: str, target_dir: str | Path) -> Path:
        source = self.resolve_version(version_id)
        target = ensure_dir(target_dir)
        for item in source.iterdir():
            destination = target / item.name
            if item.is_dir():
                if destination.exists():
                    shutil.rmtree(destination)
                shutil.copytree(item, destination)
            else:
                shutil.copy2(item, destination)
        report_path = target / "rollback_report.json"
        write_json(
            report_path,
            {
                "rolled_back_from": version_id,
                "source_snapshot": str(source),
                "split_table": str(target / "split_table.csv"),
                "seam_metrics": str(target / "seam_metrics.json"),
                "diagnostic": str(target / "diagnostic.txt"),
            },
        )
        return target
