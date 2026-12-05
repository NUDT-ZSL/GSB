"""Testable input mutations for focus candidates and depth masks."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .canonical import array_hash, canonical_json, focus_signature
from .config import load_focus_config
from .io_utils import atomic_save_npz, read_json, write_json


def copy_inputs(
    sequence_dir: str | Path,
    camera_path: str | Path,
    focus_path: str | Path,
    destination: str | Path,
) -> tuple[Path, Path, Path]:
    """Copy a sequence and its configs into a writable audit sandbox."""

    sequence_source = Path(sequence_dir)
    destination_path = Path(destination)
    target_sequence = destination_path / "sequence"
    shutil.copytree(sequence_source, target_sequence)
    target_camera = destination_path / "camera.json"
    target_focus = destination_path / "focus_candidates.json"
    shutil.copy2(camera_path, target_camera)
    shutil.copy2(focus_path, target_focus)
    return target_sequence, target_camera, target_focus


def update_focus_candidate(
    focus_path: str | Path,
    sequence_dir: str | Path,
    candidate_id: str,
    *,
    new_depth: float | None = None,
    new_target_layer: int | None = None,
    sync_embedded: bool = True,
) -> dict[str, Any]:
    focus_path = Path(focus_path)
    config = read_json(focus_path)
    candidates = config["candidates"]
    found = False
    for candidate in candidates:
        if str(candidate.get("id")) == candidate_id:
            if new_depth is not None:
                candidate["depth"] = float(new_depth)
            if new_target_layer is not None:
                candidate["target_layer"] = int(new_target_layer)
            found = True
            break
    if not found:
        raise ValueError(f"focus candidate {candidate_id!r} not found")
    write_json(focus_path, config)
    signature = focus_signature(candidates)
    if sync_embedded:
        embedded = canonical_json(candidates)
        _rewrite_frame_metadata(sequence_dir, embedded, signature)
    return {
        "candidate_id": candidate_id,
        "focus_signature": signature,
        "candidates": candidates,
        "embedded_frame_metadata_synchronized": bool(sync_embedded),
    }


def perturb_mask_frame(
    sequence_dir: str | Path,
    frame_id: int,
    layer_index: int,
    *,
    delta: float = 0.035,
) -> dict[str, Any]:
    sequence_dir = Path(sequence_dir)
    frame_path = _find_frame_path(sequence_dir, frame_id)
    with np.load(frame_path, allow_pickle=False) as data:
        arrays = {name: np.asarray(data[name]) for name in data.files}
    masks = np.asarray(arrays["depth_masks"], dtype=np.float64).copy()
    height, width, layers = masks.shape
    if layer_index < 0 or layer_index >= layers:
        raise ValueError("layer_index outside mask layer count")
    center_y = int(round(height * (0.32 + 0.10 * layer_index)))
    center_x = int(round(width * (0.46 + 0.08 * layer_index)))
    radius_y = max(3, int(round(height * 0.055)))
    radius_x = max(3, int(round(width * 0.055)))
    region = np.zeros((height, width), dtype=bool)
    region[
        max(0, center_y - radius_y) : min(height, center_y + radius_y),
        max(0, center_x - radius_x) : min(width, center_x + radius_x),
    ] = True
    masks[:, :, layer_index] = np.where(region, masks[:, :, layer_index] + delta, masks[:, :, layer_index])
    other = (layer_index + 1) % layers
    masks[:, :, other] = np.where(region, masks[:, :, other] - delta, masks[:, :, other])
    masks = np.clip(masks, 0.0, 1.0)
    masks /= np.maximum(masks.sum(axis=2, keepdims=True), 1e-12)
    mask_version = array_hash(masks, np.asarray(arrays["layer_depths"], dtype=np.float64))
    arrays["depth_masks"] = masks.astype(np.float32)
    arrays["mask_version"] = np.asarray(mask_version)
    atomic_save_npz(frame_path, **_npz_payload(arrays))
    return {
        "frame_id": int(frame_id),
        "layer_index": int(layer_index),
        "mask_version": mask_version,
        "changed_region_pixels": int(region.sum()),
    }


def _rewrite_frame_metadata(
    sequence_dir: str | Path,
    embedded_candidates: str,
    signature: str,
) -> None:
    for path in sorted(Path(sequence_dir).glob("*.npz")):
        with np.load(path, allow_pickle=False) as data:
            arrays = {name: np.asarray(data[name]) for name in data.files}
        arrays["focus_candidates_json"] = np.asarray(embedded_candidates)
        arrays["focus_signature"] = np.asarray(signature)
        atomic_save_npz(path, **_npz_payload(arrays))


def _find_frame_path(sequence_dir: Path, frame_id: int) -> Path:
    manifest = read_json(sequence_dir / "manifest.json")
    for entry in manifest.get("frames", []):
        if int(entry.get("frame_id", -1)) == frame_id:
            return sequence_dir / entry["file"]
    raise ValueError(f"frame {frame_id} not found in manifest")


def _npz_payload(arrays: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    # metadata_json is only relevant for cache objects, not source frames.
    arrays.pop("metadata_json", None)
    return arrays

