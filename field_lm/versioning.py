from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

from .config import RunConfig
from .errors import VersionConflictError
from .resources import file_sha256, write_json


class VersionRegistry:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.versions_dir = self.root / "versions"
        self.registry_path = self.versions_dir / "registry.json"
        self.current_path = self.versions_dir / "current.json"
        self.lineage_path = self.versions_dir / "lineage.json"
        self.versions_dir.mkdir(parents=True, exist_ok=True)

    def _read_registry(self) -> dict[str, Any]:
        if self.registry_path.exists():
            return json.loads(self.registry_path.read_text(encoding="utf-8"))
        return {"versions": {}, "order": []}

    def _write_registry(self, registry: dict[str, Any]) -> None:
        write_json(self.registry_path, registry)

    def publish(
        self,
        *,
        config: RunConfig,
        weights_path: str | Path,
        tokenizer_path: str | Path,
        report: dict[str, Any],
        input_hashes: dict[str, str],
        parent_key: str | None = None,
    ) -> dict[str, Any]:
        identity_key = config.identity_key()
        weights_path = Path(weights_path)
        tokenizer_path = Path(tokenizer_path)
        weights_sha = file_sha256(weights_path)
        tokenizer_sha = file_sha256(tokenizer_path)
        version_dir = self.versions_dir / identity_key
        manifest_path = version_dir / "manifest.json"
        registry = self._read_registry()

        if manifest_path.exists():
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            if existing.get("weights_sha256") == weights_sha and existing.get("tokenizer_sha256") == tokenizer_sha:
                return existing
            raise VersionConflictError(
                f"identity {identity_key} already has different weights: "
                f"{existing.get('weights_sha256')} != {weights_sha}; "
                "change vocab/split/pack/param/config identity or create a new version key"
            )

        version_dir.mkdir(parents=True, exist_ok=True)
        destination_weights = version_dir / "weights.pt"
        destination_tokenizer = version_dir / "tokenizer.json"
        if not destination_weights.exists():
            shutil.copy2(weights_path, destination_weights)
        if not destination_tokenizer.exists():
            shutil.copy2(tokenizer_path, destination_tokenizer)
        config.write_json(version_dir / "config.json")
        manifest = {
            "version_id": identity_key,
            "published_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "identity": config.identity(),
            "identity_key": identity_key,
            "weights_path": str(destination_weights),
            "tokenizer_path": str(destination_tokenizer),
            "config_path": str(version_dir / "config.json"),
            "weights_sha256": weights_sha,
            "tokenizer_sha256": tokenizer_sha,
            "input_hashes": input_hashes,
            "metrics": {
                "new_word_accuracy": report.get("metrics", {}).get("new_word_accuracy"),
                "old_word_accuracy_base": report.get("metrics", {}).get("old_word_accuracy_base"),
                "old_word_accuracy_adapted": report.get("metrics", {}).get("old_word_accuracy_adapted"),
                "old_accuracy_drop": report.get("metrics", {}).get("old_accuracy_drop"),
                "verdict_usable": report.get("verdict", {}).get("usable"),
            },
            "resource": report.get("resource", {}),
            "checks": report.get("checks", {}),
            "parent_version": parent_key or registry.get("current_key"),
        }
        write_json(manifest_path, manifest)
        registry.setdefault("versions", {})[identity_key] = {
            "manifest": str(manifest_path),
            "weights": str(destination_weights),
            "tokenizer": str(destination_tokenizer),
            "weights_sha256": weights_sha,
            "tokenizer_sha256": tokenizer_sha,
            "published_at": manifest["published_at"],
            "usable": bool(manifest["metrics"]["verdict_usable"]),
        }
        if identity_key not in registry.setdefault("order", []):
            registry["order"].append(identity_key)
        registry["current_key"] = identity_key
        self._write_registry(registry)
        write_json(self.current_path, {"current": identity_key, "manifest": str(manifest_path)})
        lineage = {"versions": registry["order"], "current": identity_key}
        if self.lineage_path.exists():
            old_lineage = json.loads(self.lineage_path.read_text(encoding="utf-8"))
            lineage["previous"] = old_lineage.get("current")
        write_json(self.lineage_path, lineage)
        return manifest

    def current_manifest(self) -> dict[str, Any] | None:
        if not self.current_path.exists():
            return None
        current = json.loads(self.current_path.read_text(encoding="utf-8"))
        return json.loads(Path(current["manifest"]).read_text(encoding="utf-8"))

    def rollback(self, identity_key: str) -> dict[str, Any]:
        registry = self._read_registry()
        if identity_key not in registry.get("versions", {}):
            raise KeyError(f"unknown version identity: {identity_key}")
        entry = registry["versions"][identity_key]
        manifest = json.loads(Path(entry["manifest"]).read_text(encoding="utf-8"))
        write_json(self.current_path, {"current": identity_key, "manifest": entry["manifest"], "rolled_back_at": time.time()})
        lineage = json.loads(self.lineage_path.read_text(encoding="utf-8")) if self.lineage_path.exists() else {"versions": registry["order"]}
        lineage["previous"] = lineage.get("current")
        lineage["current"] = identity_key
        write_json(self.lineage_path, lineage)
        return manifest


def atomic_torch_save(path: str | Path, payload: dict[str, Any]) -> None:
    import torch

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    torch.save(payload, temporary)
    os.replace(temporary, path)
