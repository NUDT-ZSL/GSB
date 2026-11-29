from __future__ import annotations

from pathlib import Path
from typing import Any

from .utils import read_json, safe_name, write_json


STORE_SCHEMA_VERSION = 1


def version_filename(rotation_version: str) -> str:
    return f"{safe_name(rotation_version)}.json"


def load_version_index(store_dir: Path, rotation_version: str) -> dict[str, Any] | None:
    path = store_dir / "versions" / version_filename(rotation_version)
    if not path.is_file():
        return None
    return read_json(path)


def latest_pointer(store_dir: Path) -> dict[str, Any] | None:
    path = store_dir / "latest.json"
    if not path.is_file():
        return None
    return read_json(path)


def load_latest_index(store_dir: Path) -> dict[str, Any] | None:
    pointer = latest_pointer(store_dir)
    if pointer is None:
        return None
    version = pointer.get("rotation_version")
    if version is None:
        return None
    return load_version_index(store_dir, str(version))


def save_version_index(store_dir: Path, index: dict[str, Any]) -> Path:
    rotation_version = str(index["rotation_version"])
    version_path = store_dir / "versions" / version_filename(rotation_version)
    write_json(version_path, index)
    payload = {
        "store_schema_version": STORE_SCHEMA_VERSION,
        "rotation_version": rotation_version,
        "index_path": str(version_path.relative_to(store_dir)),
        "index_sha256": index.get("index_sha256"),
    }
    write_json(store_dir / "latest.json", payload)
    write_json(store_dir / "index.json", index)
    return version_path


def save_asset_catalog(store_dir: Path, catalog: dict[str, Any]) -> None:
    write_json(store_dir / "asset_catalog.json", catalog)
