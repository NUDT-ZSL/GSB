"""Local JSON/NPZ reports and view/light-parameter snapshots."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_VERSION
from .errors import (
    E_INPUT_MISSING,
    E_SCHEMA_INCOMPATIBLE,
    E_SCENE_HASH_MISMATCH,
    E_SNAPSHOT_CORRUPT,
    E_VIEW_NOT_FOUND,
    BusinessError,
)
from .lights import LightSet


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, np.ndarray):
        return _json_ready(value.tolist())
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, float):
        if not np.isfinite(value):
            return None
        return value
    return value


def write_json(path: str | Path, data: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_json_ready(data), indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


def read_json(path: str | Path, error_code: str = E_SCHEMA_INCOMPATIBLE) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise BusinessError(E_INPUT_MISSING, f"JSON file not found: {path}", {"path": str(path)})
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise BusinessError(error_code, f"JSON file is invalid: {path}", {"path": str(path), "reason": str(exc)}) from exc


def _array_digest(arrays: dict[str, np.ndarray]) -> str:
    digest = hashlib.sha256()
    for key in sorted(arrays):
        array = np.ascontiguousarray(arrays[key])
        digest.update(key.encode("utf-8"))
        digest.update(str(array.shape).encode("utf-8"))
        digest.update(str(array.dtype).encode("utf-8"))
        digest.update(array.tobytes())
    return digest.hexdigest()


SNAPSHOT_REQUIRED_ARRAYS = {
    "irradiance",
    "initial_irradiance",
    "reference_irradiance",
    "variance",
    "standard_error",
    "initial_variance",
    "initial_standard_error",
    "sample_count",
    "initial_sample_count",
    "high_variance_mask",
    "insufficient_mask",
    "resampled_mask",
    "effective_sample_size",
    "normal_diff_magnitude",
}


def save_snapshot(
    root: str | Path,
    arrays: dict[str, np.ndarray],
    metadata: dict[str, Any],
) -> dict[str, str]:
    root = Path(root)
    view_index = int(metadata["view_index"])
    scene_hash = str(metadata["scene_hash"])
    directory = root / "snapshots" / f"view_{view_index:02d}" / scene_hash[:16]
    directory.mkdir(parents=True, exist_ok=True)
    metadata = dict(metadata)
    metadata["schema_version"] = SCHEMA_VERSION
    metadata["array_sha256"] = _array_digest(arrays)
    metadata["snapshot_id"] = directory.name
    npz_path = directory / "snapshot.npz"
    json_path = directory / "snapshot.json"
    np.savez_compressed(npz_path, **arrays)
    write_json(json_path, metadata)
    _update_index(root, npz_path, json_path, metadata)
    return {
        "snapshot_dir": str(directory),
        "snapshot_npz": str(npz_path),
        "snapshot_json": str(json_path),
        "snapshot_id": directory.name,
    }


def _update_index(root: Path, npz_path: Path, json_path: Path, metadata: dict[str, Any]) -> None:
    index_path = root / "snapshots" / "index.json"
    entries: list[dict[str, Any]] = []
    if index_path.exists():
        try:
            entries = json.loads(index_path.read_text(encoding="utf-8")).get("entries", [])
        except Exception:
            entries = []
    entry = {
        "snapshot_npz": str(npz_path.relative_to(root)),
        "snapshot_json": str(json_path.relative_to(root)),
        "snapshot_id": metadata["snapshot_id"],
        "view_index": metadata["view_index"],
        "view_id": metadata["view_id"],
        "scene_hash": metadata["scene_hash"],
        "geometry_hash": metadata["geometry_hash"],
        "lights_hash": metadata["lights_hash"],
        "scene_seed": metadata.get("scene_seed"),
        "resample_count": metadata.get("sampling_config", {}).get("resample_samples"),
        "kind": metadata.get("kind", "full"),
    }
    entries = [item for item in entries if item.get("snapshot_npz") != entry["snapshot_npz"]]
    entries.append(entry)
    write_json(index_path, {"schema_version": SCHEMA_VERSION, "entries": entries})


def resolve_snapshot_path(path: str | Path) -> tuple[Path, Path]:
    path = Path(path)
    if path.is_dir():
        npz = path / "snapshot.npz"
        js = path / "snapshot.json"
    else:
        npz = path
        js = path.with_suffix(".json")
    if not npz.exists():
        raise BusinessError(E_INPUT_MISSING, f"snapshot data file not found: {npz}", {"path": str(npz)})
    if not js.exists():
        raise BusinessError(E_INPUT_MISSING, f"snapshot metadata file not found: {js}", {"path": str(js)})
    return npz, js


def load_snapshot(
    path: str | Path,
    expected_geometry_hash: str | None = None,
    expected_view_index: int | None = None,
    expected_resolution: tuple[int, int] | None = None,
) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    npz_path, json_path = resolve_snapshot_path(path)
    try:
        metadata = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise BusinessError(
            E_SNAPSHOT_CORRUPT,
            "snapshot metadata cannot be parsed",
            {"path": str(json_path), "reason": str(exc)},
        ) from exc
    if metadata.get("schema_version") != SCHEMA_VERSION:
        raise BusinessError(
            E_SCHEMA_INCOMPATIBLE,
            "snapshot schema version is incompatible",
            {"expected": SCHEMA_VERSION, "actual": metadata.get("schema_version")},
        )
    if expected_geometry_hash is not None and metadata.get("geometry_hash") != expected_geometry_hash:
        raise BusinessError(
            E_SCENE_HASH_MISMATCH,
            "snapshot geometry is incompatible with the current scene",
            {
                "expected_geometry_hash": expected_geometry_hash,
                "snapshot_geometry_hash": metadata.get("geometry_hash"),
                "snapshot_path": str(npz_path),
            },
        )
    if expected_view_index is not None and int(metadata.get("view_index", -1)) != int(expected_view_index):
        raise BusinessError(
            E_VIEW_NOT_FOUND,
            "snapshot does not correspond to the requested camera view",
            {"expected_view_index": int(expected_view_index), "snapshot_view_index": metadata.get("view_index")},
        )
    try:
        with np.load(npz_path, allow_pickle=False) as loaded:
            arrays = {key: loaded[key] for key in loaded.files}
    except Exception as exc:
        raise BusinessError(
            E_SNAPSHOT_CORRUPT,
            "snapshot arrays cannot be read",
            {"path": str(npz_path), "reason": str(exc)},
        ) from exc
    missing = sorted(SNAPSHOT_REQUIRED_ARRAYS - set(arrays))
    if missing:
        raise BusinessError(
            E_SNAPSHOT_CORRUPT,
            "snapshot is missing required arrays",
            {"path": str(npz_path), "missing_arrays": missing},
        )
    if expected_resolution is not None and arrays["irradiance"].shape != expected_resolution:
        raise BusinessError(
            E_SCHEMA_INCOMPATIBLE,
            "snapshot resolution is incompatible with the current scene",
            {"expected": list(expected_resolution), "actual": list(arrays["irradiance"].shape)},
        )
    actual_digest = _array_digest(arrays)
    if actual_digest != metadata.get("array_sha256"):
        raise BusinessError(
            E_SNAPSHOT_CORRUPT,
            "snapshot array digest does not match metadata",
            {"path": str(npz_path), "expected": metadata.get("array_sha256"), "actual": actual_digest},
        )
    return arrays, metadata


def latest_snapshot(
    root: str | Path,
    view_index: int | None = None,
    kind: str | None = None,
) -> Path:
    root = Path(root)
    index_path = root / "snapshots" / "index.json"
    if not index_path.exists():
        raise BusinessError(E_INPUT_MISSING, "snapshot index not found", {"path": str(index_path)})
    index = read_json(index_path, E_SNAPSHOT_CORRUPT)
    entries = index.get("entries", [])
    if view_index is not None:
        entries = [item for item in entries if int(item.get("view_index", -1)) == int(view_index)]
    if kind is not None:
        entries = [item for item in entries if item.get("kind") == kind]
    if not entries:
        raise BusinessError(
            E_VIEW_NOT_FOUND,
            "no snapshot exists for the requested view",
            {"view_index": view_index, "root": str(root)},
        )
    return root / entries[-1]["snapshot_npz"]


def snapshot_lights(metadata: dict[str, Any]) -> LightSet:
    try:
        return LightSet.from_dict(metadata["lights"])
    except Exception as exc:
        raise BusinessError(
            E_SNAPSHOT_CORRUPT,
            "snapshot light parameters are invalid",
            {"reason": str(exc), "snapshot_id": metadata.get("snapshot_id")},
        ) from exc
