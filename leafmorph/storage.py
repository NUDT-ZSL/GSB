"""Content-addressed local persistence for generated publication bundles."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from .util import read_json, sha256_file, write_json


def directory_file_hashes(path: str | Path) -> dict[str, str]:
    root = Path(path)
    result: dict[str, str] = {}
    for file_path in sorted(path for path in root.rglob("*") if path.is_file()):
        if file_path.name.startswith("."):
            continue
        result[str(file_path.relative_to(root))] = sha256_file(file_path)
    return result


def write_bundle_atomically(
    target: str | Path,
    writer: Callable[[Path], None],
    *,
    force: bool = False,
) -> dict[str, Any]:
    target_path = Path(target)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(
            prefix=f".bundle-{target_path.name}-",
            dir=target_path.parent,
        )
    )
    try:
        writer(temporary)
        new_hashes = directory_file_hashes(temporary)
        if target_path.exists():
            existing_hashes = directory_file_hashes(target_path)
            if existing_hashes == new_hashes:
                shutil.rmtree(temporary)
                return {
                    "status": "unchanged",
                    "target": str(target_path),
                    "file_hashes": existing_hashes,
                }
            if not force:
                raise RuntimeError(
                    "same input version produced different bytes in "
                    f"{target_path}; use force only after checking the input version"
                )
            shutil.rmtree(target_path)
        os.replace(temporary, target_path)
        return {
            "status": "written",
            "target": str(target_path),
            "file_hashes": new_hashes,
        }
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def write_latest_pointer(task_dir: str | Path, payload: dict[str, Any]) -> None:
    write_json(Path(task_dir) / "latest.json", payload)


def write_history_index(task_dir: str | Path, species_id: str, task_id: str) -> list[dict[str, Any]]:
    task_path = Path(task_dir)
    entries: list[dict[str, Any]] = []
    for version_dir in sorted(task_path.glob("v_*")):
        if not version_dir.is_dir():
            continue
        manifest_path = version_dir / "manifest.json"
        if not manifest_path.exists():
            continue
        manifest = read_json(manifest_path)
        entries.append(
            {
                "species_id": species_id,
                "task_id": task_id,
                "input_version": manifest["input_version"],
                "sample_version": manifest["sample_version"],
                "relative_path": str(version_dir.relative_to(task_path.parent.parent)),
                "manifest_sha256": sha256_file(manifest_path),
                "status": manifest.get("status", "unknown"),
                "review_count": manifest.get("review_count", 0),
            }
        )
    write_json(
        task_path / "history.json",
        {
            "schema_version": "local-history-1.0",
            "species_id": species_id,
            "task_id": task_id,
            "versions": entries,
            "version_count": len(entries),
        },
    )
    return entries


def read_history(task_dir: str | Path, species_id: str, task_id: str) -> dict[str, Any]:
    history_path = Path(task_dir) / "history.json"
    if history_path.exists():
        return read_json(history_path)
    entries = write_history_index(task_dir, species_id, task_id)
    return {
        "schema_version": "local-history-1.0",
        "species_id": species_id,
        "task_id": task_id,
        "versions": entries,
        "version_count": len(entries),
    }
