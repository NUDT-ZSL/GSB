from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from .io_utils import read_json, write_json, write_csv

SNAPSHOT_FILE = "snapshot.npz"
META_FILE = "snapshot_meta.json"
MAPPING_FILE = "vertex_atlas_mapping.csv"


def next_version(root: Path | str) -> str:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    versions = []
    for path in root.glob("v*"):
        if path.is_dir() and (path / META_FILE).exists():
            suffix = path.name[1:]
            if suffix.isdigit():
                versions.append(int(suffix))
    return f"v{max(versions, default=0) + 1:04d}"


def save_snapshot(
    snapshot_root: Path | str,
    mesh: Dict[str, np.ndarray],
    atlas: np.ndarray,
    mapping_rows: Sequence[Dict[str, Any]],
    config: Any,
    sample_dir: Path | str,
    version: Optional[str] = None,
    layer_cache_dir: Optional[Path | str] = None,
    extra_meta: Optional[Dict[str, Any]] = None,
) -> Path:
    root = Path(snapshot_root)
    version = version or next_version(root)
    snapshot_dir = root / version
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    arrays = {key: value for key, value in mesh.items() if isinstance(value, np.ndarray)}
    arrays["atlas"] = np.asarray(atlas)
    np.savez_compressed(snapshot_dir / SNAPSHOT_FILE, **arrays)
    if mapping_rows:
        fields = list(mapping_rows[0].keys())
        write_csv(snapshot_dir / MAPPING_FILE, mapping_rows, fields)

    meta = {
        "version": version,
        "config": config.to_dict() if hasattr(config, "to_dict") else dict(config),
        "config_signature": getattr(config, "config_signature", ""),
        "sample_dir": str(Path(sample_dir).resolve()),
        "vertex_count": int(len(mesh["vertices"])),
        "face_count": int(len(mesh["faces"])),
        "support_vertex_count": int(np.sum(mesh.get("support_mask", np.zeros(len(mesh["vertices"]), dtype=bool)))),
        "atlas_shape": list(np.asarray(atlas).shape),
    }
    if extra_meta:
        meta.update(extra_meta)
    write_json(snapshot_dir / META_FILE, meta)

    if layer_cache_dir is not None and Path(layer_cache_dir).exists():
        target_cache = snapshot_dir / "layer_cache"
        if target_cache.exists():
            shutil.rmtree(target_cache)
        shutil.copytree(layer_cache_dir, target_cache)
    return snapshot_dir


def load_snapshot(snapshot_dir: Path | str) -> Dict[str, Any]:
    snapshot_dir = Path(snapshot_dir)
    meta = read_json(snapshot_dir / META_FILE)
    arrays = np.load(snapshot_dir / SNAPSHOT_FILE, allow_pickle=False)
    return {"directory": snapshot_dir, "meta": meta, "arrays": arrays}


def list_snapshots(root: Path | str) -> List[Dict[str, Any]]:
    root = Path(root)
    if not root.exists():
        return []
    rows = []
    for path in sorted(root.glob("v*")):
        meta_path = path / META_FILE
        if meta_path.exists():
            meta = read_json(meta_path)
            rows.append({"version": meta.get("version", path.name), "path": str(path), "meta": meta})
    return rows


def _contiguous_intervals(values: Sequence[int]) -> List[Dict[str, int]]:
    if not values:
        return []
    ordered = sorted(int(value) for value in values)
    intervals: List[Dict[str, int]] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value == previous + 1:
            previous = value
        else:
            intervals.append({"start_layer": start, "end_layer": previous})
            start = previous = value
    intervals.append({"start_layer": start, "end_layer": previous})
    for interval in intervals:
        interval["layer_count"] = interval["end_layer"] - interval["start_layer"] + 1
    return intervals


def compare_snapshots(old_dir: Path | str, new_dir: Path | str, report_path: Path | str | None = None) -> Dict[str, Any]:
    old = load_snapshot(old_dir)
    new = load_snapshot(new_dir)
    old_arrays = old["arrays"]
    new_arrays = new["arrays"]

    old_uid = old_arrays["vertex_ray_uid"] if "vertex_ray_uid" in old_arrays else np.arange(len(old_arrays["vertices"]))
    new_uid = new_arrays["vertex_ray_uid"] if "vertex_ray_uid" in new_arrays else np.arange(len(new_arrays["vertices"]))
    old_positions = old_arrays["vertices"]
    new_positions = new_arrays["vertices"]
    old_normals = old_arrays["vertex_normals"]
    new_normals = new_arrays["vertex_normals"]
    old_layers = old_arrays["vertex_layer"]
    new_layers = new_arrays["vertex_layer"]

    old_uid_to_index = {int(uid): index for index, uid in enumerate(old_uid)}
    common_new_indices: List[int] = []
    common_old_indices: List[int] = []
    for new_index, uid in enumerate(new_uid):
        old_index = old_uid_to_index.get(int(uid))
        if old_index is not None:
            common_new_indices.append(new_index)
            common_old_indices.append(old_index)
    common_new = np.asarray(common_new_indices, dtype=np.int64)
    common_old = np.asarray(common_old_indices, dtype=np.int64)

    if len(common_new):
        position_diff = np.linalg.norm(new_positions[common_new] - old_positions[common_old], axis=1)
        normal_dot = np.sum(new_normals[common_new] * old_normals[common_old], axis=1)
        normal_angle = np.degrees(np.arccos(np.clip(normal_dot, -1.0, 1.0)))
    else:
        position_diff = np.zeros(0)
        normal_angle = np.zeros(0)

    attribute_diffs: Dict[str, float] = {}
    for attribute in ("sight_weight", "visible_view_count"):
        if attribute in old_arrays.files and attribute in new_arrays.files and len(common_new):
            old_value = old_arrays[attribute][common_old].astype(float)
            new_value = new_arrays[attribute][common_new].astype(float)
            attribute_diffs[attribute] = float(np.max(np.abs(new_value - old_value)))
    if "vertex_color" in old_arrays.files and "vertex_color" in new_arrays.files and len(common_new):
        color_diff = np.max(np.abs(new_arrays["vertex_color"][common_new, :3] - old_arrays["vertex_color"][common_old, :3]))
        attribute_diffs["vertex_color_rgb"] = float(color_diff)

    atlas_diff = None
    if "atlas" in old_arrays.files and "atlas" in new_arrays.files:
        old_atlas = old_arrays["atlas"]
        new_atlas = new_arrays["atlas"]
        if old_atlas.shape == new_atlas.shape:
            atlas_diff = float(np.max(np.abs(new_atlas - old_atlas)))
        else:
            atlas_diff = {"shape_old": list(old_atlas.shape), "shape_new": list(new_atlas.shape)}

    old_layer_counts = {int(layer): int(np.sum(old_layers == layer)) for layer in np.unique(old_layers)}
    new_layer_counts = {int(layer): int(np.sum(new_layers == layer)) for layer in np.unique(new_layers)}
    affected_layer_ids = set(old_layer_counts) | set(new_layer_counts)
    layer_changed_vertices: Dict[int, int] = {}
    if len(common_new):
        old_layer_by_uid = {int(uid): int(layer) for uid, layer in zip(old_uid, old_layers)}
        for new_index in common_new:
            uid = int(new_uid[new_index])
            old_layer = old_layer_by_uid.get(uid)
            new_layer = int(new_layers[new_index])
            if old_layer is not None and old_layer != new_layer:
                layer_changed_vertices[new_layer] = layer_changed_vertices.get(new_layer, 0) + 1
        count_changed_layers = {
            layer for layer in affected_layer_ids if old_layer_counts.get(layer, 0) != new_layer_counts.get(layer, 0)
        }
        affected_layer_ids = count_changed_layers | set(layer_changed_vertices)

    intervals = _contiguous_intervals(list(affected_layer_ids))
    interval_reports = []
    for interval in intervals:
        start, end = interval["start_layer"], interval["end_layer"]
        layer_ids = list(range(start, end + 1))
        interval_reports.append(
            {
                **interval,
                "old_vertex_count": int(sum(old_layer_counts.get(layer, 0) for layer in layer_ids)),
                "new_vertex_count": int(sum(new_layer_counts.get(layer, 0) for layer in layer_ids)),
                "layer_mapping_changed_vertices": int(sum(layer_changed_vertices.get(layer, 0) for layer in layer_ids)),
            }
        )

    ordered_same_uid = bool(
        len(old_uid) == len(new_uid) and np.array_equal(old_uid, new_uid)
    )
    exact_positions = bool(len(position_diff) == len(old_positions) == len(new_positions) and np.max(position_diff, initial=0.0) < 1.0e-10)
    normal_array_exact = bool(
        len(common_new) == len(old_normals) == len(new_normals)
        and np.array_equal(old_normals[common_old], new_normals[common_new])
    )
    exact_normals = bool(
        normal_array_exact
        or (len(normal_angle) == len(old_normals) == len(new_normals) and np.max(normal_angle, initial=0.0) < 1.0e-5)
    )
    exact_attributes = all(value < 1.0e-10 for value in attribute_diffs.values() if isinstance(value, float))

    report = {
        "old_snapshot": str(old["directory"]),
        "new_snapshot": str(new["directory"]),
        "old_version": old["meta"].get("version"),
        "new_version": new["meta"].get("version"),
        "old_config_signature": old["meta"].get("config_signature"),
        "new_config_signature": new["meta"].get("config_signature"),
        "old_vertex_count": int(len(old_positions)),
        "new_vertex_count": int(len(new_positions)),
        "common_vertices_by_ray_uid": int(len(common_new)),
        "added_vertices": int(len(new_uid) - len(common_new)),
        "removed_vertices": int(len(old_uid) - len(common_old)),
        "ordered_uid_identical": ordered_same_uid,
        "position_max_abs_diff": float(np.max(position_diff)) if len(position_diff) else 0.0,
        "position_rms_abs_diff": float(np.sqrt(np.mean(position_diff**2))) if len(position_diff) else 0.0,
        "normal_max_angle_deg": float(np.max(normal_angle)) if len(normal_angle) else 0.0,
        "attribute_max_diffs": attribute_diffs,
        "atlas_max_abs_diff": atlas_diff,
        "exact_position_match": exact_positions,
        "exact_normal_match": exact_normals,
        "normal_array_exact": normal_array_exact,
        "exact_attribute_match": exact_attributes,
        "changed_layer_intervals": interval_reports,
    }
    if report_path is not None:
        write_json(report_path, report)
    return report
